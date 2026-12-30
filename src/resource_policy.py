"""CPU-only deployment limits and content-free process-tree monitoring."""

from __future__ import annotations

import os
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from tempfile import gettempdir
from threading import Event, Lock, Thread
from time import monotonic
from typing import Annotated, Literal

import psutil
import yaml
from pydantic import BaseModel, ConfigDict, Field


ROOT = Path(__file__).resolve().parents[1]
Threads = Annotated[int, Field(ge=1, le=16)]
CPU_PEAK_WINDOW_SECONDS = 1.0


class ResourcePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    application_memory_mib: int = Field(ge=1)
    sample_interval_ms: int = Field(ge=10, le=1000)
    max_concurrent_batches: Literal[1]
    max_concurrent_documents: int = Field(ge=1, le=3)
    max_concurrent_legacy_conversions: int = Field(ge=1, le=2)
    paddleocr_threads: Threads
    opencv_threads: Threads
    libreoffice_threads: Threads
    pytorch_intra_op_threads: Threads
    pytorch_inter_op_threads: Threads
    onnx_intra_op_threads: Threads
    onnx_inter_op_threads: Threads
    hard_cpu_percent: Literal[None]

    @property
    def legacy_prefetch_workers(self) -> int:
        return min(self.max_concurrent_documents - 1, self.max_concurrent_legacy_conversions)

    def configure_opencv(self, cv2) -> None:
        cv2.setNumThreads(self.opencv_threads)

    def configure_pytorch(self, torch) -> None:
        """Call once at startup before any PyTorch parallel work."""
        torch.set_num_threads(self.pytorch_intra_op_threads)
        torch.set_num_interop_threads(self.pytorch_inter_op_threads)
        torch.set_default_device("cpu")

    def onnx_session_arguments(self, onnxruntime) -> dict:
        """Pass these arguments when constructing a reusable inference session."""
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = self.onnx_intra_op_threads
        options.inter_op_num_threads = self.onnx_inter_op_threads
        options.execution_mode = onnxruntime.ExecutionMode.ORT_SEQUENTIAL
        return {"sess_options": options, "providers": ["CPUExecutionProvider"]}

    def libreoffice_environment(self) -> dict[str, str]:
        threads = str(self.libreoffice_threads)
        return {**os.environ, "MAX_CONCURRENCY": threads, "OMP_NUM_THREADS": threads}


def load_resource_policy(root: Path = ROOT) -> ResourcePolicy:
    preferred = root / "configs" / "resource_policy.yaml"
    path = preferred if preferred.exists() else ROOT / "configs" / preferred.name
    try:
        return ResourcePolicy.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (ValueError, yaml.YAMLError):
        raise ValueError("Invalid deployment resource policy.") from None


_ACTIVE: ContextVar[ResourcePolicy | None] = ContextVar("deployment_resource_policy", default=None)
_BATCH = Lock()


def active_resource_policy() -> ResourcePolicy:
    return _ACTIVE.get() or load_resource_policy()


@contextmanager
def use_resource_policy(policy: ResourcePolicy):
    token = _ACTIVE.set(policy)
    try:
        yield
    finally:
        _ACTIVE.reset(token)


class ResourceLimitError(RuntimeError):
    """A deployment resource constraint rejected or interrupted a batch."""


@contextmanager
def _session_slot():
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
        kernel.CreateMutexW.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.ReleaseMutex.argtypes = kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.ReleaseMutex.restype = kernel.CloseHandle.restype = wintypes.BOOL
        handle = kernel.CreateMutexW(None, False, r"Local\ResumeParsecDeploymentBatch")
        if not handle:
            raise OSError("Deployment batch lock unavailable.")
        try:
            # An abandoned mutex is also acquired by this caller.
            if kernel.WaitForSingleObject(handle, 0) not in {0, 0x80}:
                raise ResourceLimitError("Another deployment batch is active or its lock is unavailable.")
            try:
                yield
            finally:
                kernel.ReleaseMutex(handle)
        finally:
            kernel.CloseHandle(handle)
    else:
        import fcntl

        path = Path(gettempdir()) / f"resumeparsec-deployment-{os.getuid()}.lock"
        descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ResourceLimitError("Another deployment batch is active.") from None
            yield
        finally:
            os.close(descriptor)


@contextmanager
def deployment_batch(policy: ResourcePolicy):
    """Admit one production batch in this OS session and bind its settings."""
    if not _BATCH.acquire(blocking=False):
        raise ResourceLimitError("Another deployment batch is active.")
    try:
        with _session_slot(), use_resource_policy(policy):
            yield
    finally:
        _BATCH.release()


@dataclass(frozen=True)
class ResourceUsage:
    elapsed_seconds: float
    peak_rss_bytes: int
    mean_host_cpu_percent: float
    peak_host_cpu_percent: float
    cpu_peak_window_seconds: float
    samples: int
    memory_budget_exceeded: bool
    observation_incomplete: bool


class ProcessTreeMonitor:
    """Sample RSS and CPU deltas. A short-lived descendant can escape a sample."""

    def __init__(self, policy: ResourcePolicy):
        self.policy = policy
        self.exceeded = Event()
        self._stop = Event()
        self._incomplete = Event()
        self._sampling = Lock()
        self._root = psutil.Process()
        self._cores = psutil.cpu_count() or 1
        self._previous = {}
        self._previous_time = None
        self._peak_rss = self._peak_cpu = self._total_cpu = self._cpu_time = self._samples = 0
        self._window_cpu = self._window_time = 0.0
        self._thread = Thread(target=self._poll, name="extraction-resource-monitor")
        self.usage: ResourceUsage | None = None

    def _sample(self) -> None:
        now = monotonic()
        rss = cpu = 0
        current = {}
        for process in (self._root, *self._root.children(recursive=True)):
            try:
                rss += process.memory_info().rss
                identity = (process.pid, process.create_time())
                times = process.cpu_times()
            except psutil.NoSuchProcess:
                continue
            except psutil.AccessDenied:
                self._incomplete.set()
                continue
            seconds = times.user + times.system
            current[identity] = seconds
            previous = self._previous.get(identity)
            if previous is not None:
                cpu += max(seconds - previous, 0)
        if self._previous_time is not None:
            elapsed = now - self._previous_time
            self._total_cpu += cpu
            self._cpu_time += elapsed
            self._window_cpu += cpu
            self._window_time += elapsed
            # Windows per-process CPU counters can advance by one scheduler tick
            # between two near-simultaneous snapshots, including forced refreshes.
            if self._window_time >= CPU_PEAK_WINDOW_SECONDS:
                percent = 100 * self._window_cpu / (self._window_time * self._cores)
                self._peak_cpu = max(self._peak_cpu, percent)
                self._window_cpu = self._window_time = 0.0
        self._previous = current
        self._previous_time = now
        self._peak_rss = max(self._peak_rss, rss)
        self._samples += 1
        if rss > self.policy.application_memory_mib * 2**20:
            self.exceeded.set()

    def _poll(self) -> None:
        while not self._stop.wait(self.policy.sample_interval_ms / 1000):
            with self._sampling:
                self._sample()

    def require_budget(self, *, refresh: bool = False) -> None:
        if refresh:
            with self._sampling:
                self._sample()
        if self.exceeded.is_set():
            raise ResourceLimitError("Extraction process tree exceeded its monitored memory budget.")
        if self._incomplete.is_set():
            raise ResourceLimitError("Extraction process-tree resources could not be fully observed.")

    def __enter__(self) -> ProcessTreeMonitor:
        self._started = monotonic()
        self._sample()
        self._thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self._stop.set()
        self._thread.join()
        self._sample()
        mean_cpu = 100 * self._total_cpu / (self._cpu_time * self._cores) if self._cpu_time else 0.0
        self.usage = ResourceUsage(monotonic() - self._started, self._peak_rss, mean_cpu,
                                   max(self._peak_cpu, mean_cpu), CPU_PEAK_WINDOW_SECONDS,
                                   self._samples, self.exceeded.is_set(), self._incomplete.is_set())
