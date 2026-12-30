"""Bound the lifetime of a local, one-shot document converter."""

from __future__ import annotations

import os
import shutil
import subprocess
from concurrent.futures import CancelledError
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from tempfile import mkdtemp
from threading import Condition, Event
from time import monotonic, sleep

from src.resource_policy import active_resource_policy

DIRECTORY_CLEANUP_NOTE = "Owned converter temporary directory cleanup failed."
TERMINATION_NOTE = "Owned converter termination could not be confirmed."
# Job completion can precede release of an inherited Windows file handle.
_CLEANUP_RETRY_DELAYS = (0, 0.005, 0.010, 0.020, 0.040, 0.080)
_CANCELLATION: ContextVar[tuple[Event, ...]] = ContextVar("converter_cancellation", default=())
_SLOTS = Condition()
_ACTIVE_CONVERTERS = 0


@contextmanager
def converter_cancellation(*events: Event):
    """Bind cooperative cancellation to this worker's converter calls."""
    token = _CANCELLATION.set(events)
    try:
        yield
    finally:
        _CANCELLATION.reset(token)


def remove_owned_converter_directory(directory: Path) -> None:
    """Retry Windows sharing/lock failures only, with at most 155 ms of backoff."""
    for delay in _CLEANUP_RETRY_DELAYS:
        try:
            shutil.rmtree(directory)
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) not in {32, 33}:
                raise
        if delay:
            sleep(delay)
    shutil.rmtree(directory)


@contextmanager
def owned_converter_directory(directory: Path | None):
    """Clean an owned directory without replacing an exception from its user."""
    primary = None
    try:
        yield directory
    except BaseException as exc:
        primary = exc
        raise
    finally:
        if directory is not None:
            try:
                remove_owned_converter_directory(directory)
            except OSError:
                if primary is None:
                    raise
                if DIRECTORY_CLEANUP_NOTE not in getattr(primary, "__notes__", ()):
                    primary.add_note(DIRECTORY_CLEANUP_NOTE)


@contextmanager
def temporary_converter_directory(*, prefix: str, parent: Path):
    """Create and clean a private converter stage within its owning operation."""
    with owned_converter_directory(Path(mkdtemp(prefix=prefix, dir=parent))) as directory:
        yield directory


class ProcessCleanupError(OSError):
    """The converter's owned processes could not be confirmed stopped."""


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _CREATE_SUSPENDED = 0x00000004
    _JOB_OBJECT_BASIC_ACCOUNTING = 1
    _JOB_OBJECT_EXTENDED_LIMIT = 9
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000

    class _BasicLimit(ctypes.Structure):
        _fields_ = [
            ("per_process_time", ctypes.c_int64), ("per_job_time", ctypes.c_int64),
            ("flags", wintypes.DWORD), ("min_working_set", ctypes.c_size_t),
            ("max_working_set", ctypes.c_size_t), ("active_limit", wintypes.DWORD),
            ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
            ("scheduling", wintypes.DWORD),
        ]

    class _ExtendedLimit(ctypes.Structure):
        _fields_ = [
            ("basic", _BasicLimit), ("io_counters", ctypes.c_uint64 * 6),
            ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
            ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t),
        ]

    class _Accounting(ctypes.Structure):
        _fields_ = [
            ("times", ctypes.c_int64 * 4), ("page_faults", wintypes.DWORD),
            ("total", wintypes.DWORD), ("active", wintypes.DWORD),
            ("terminated", wintypes.DWORD),
        ]

    _kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    _kernel.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel.SetInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    )
    _kernel.QueryInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
    )
    _kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _kernel.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _kernel.CloseHandle.argtypes = (wintypes.HANDLE,)

    def _check(result):
        if not result:
            raise ctypes.WinError(ctypes.get_last_error())
        return result

    class _WindowsJob:
        def __init__(self) -> None:
            self.handle = _check(_kernel.CreateJobObjectW(None, None))
            limits = _ExtendedLimit()
            limits.basic.flags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            try:
                _check(_kernel.SetInformationJobObject(
                    self.handle, _JOB_OBJECT_EXTENDED_LIMIT, ctypes.byref(limits), ctypes.sizeof(limits),
                ))
            except BaseException:
                self.close()
                raise

        def assign(self, process: subprocess.Popen) -> None:
            # CPython retains the original process handle, avoiding a PID reopen.
            _check(_kernel.AssignProcessToJobObject(self.handle, int(process._handle)))

        def active(self) -> int:
            info = _Accounting()
            _check(_kernel.QueryInformationJobObject(
                self.handle, _JOB_OBJECT_BASIC_ACCOUNTING, ctypes.byref(info), ctypes.sizeof(info), None,
            ))
            return info.active

        def drain(self) -> None:
            if not self.active():
                return
            _check(_kernel.TerminateJobObject(self.handle, 1))
            deadline = monotonic() + 5
            while self.active():
                if monotonic() >= deadline:
                    raise ProcessCleanupError("Converter job did not exit.")
                sleep(0.01)

        def close(self) -> None:
            _check(_kernel.CloseHandle(self.handle))


def _resume_windows(process: subprocess.Popen) -> None:
    import psutil

    try:
        psutil.Process(process.pid).resume()
    except psutil.Error as exc:
        raise OSError("Converter could not be resumed after job registration.") from exc


def _stop(process: subprocess.Popen | None, job, attached: bool) -> None:
    if job is not None:
        try:
            # A launcher that failed registration is still suspended.
            if process is not None and not attached and process.poll() is None:
                process.kill()
            job.drain()
        finally:
            job.close()
    elif process is not None:
        from signal import SIGKILL

        try:
            os.killpg(process.pid, SIGKILL)
        except ProcessLookupError:
            pass
    if process is not None and process.poll() is None:
        process.wait(timeout=5)


@contextmanager
def _converter_slot(limit, cancelled):
    global _ACTIVE_CONVERTERS
    with _SLOTS:
        while _ACTIVE_CONVERTERS >= limit:
            if any(event.is_set() for event in cancelled):
                raise CancelledError()
            _SLOTS.wait(timeout=0.1 if cancelled else None)
        _ACTIVE_CONVERTERS += 1
    try:
        yield
    finally:
        with _SLOTS:
            _ACTIVE_CONVERTERS -= 1
            _SLOTS.notify_all()


def wait_for_owned_converter(args: list[str], timeout: float, *, stderr) -> int:
    """Run the converter in an isolated process group and drain it before returning."""
    policy = active_resource_policy()
    cancelled = _CANCELLATION.get()
    with _converter_slot(policy.max_concurrent_legacy_conversions, cancelled):
        return _wait_for_owned_converter(args, timeout, stderr, cancelled, policy.libreoffice_environment())


def _wait_for_owned_converter(args, timeout, stderr, cancelled, environment):
    if any(event.is_set() for event in cancelled):
        raise CancelledError()
    if os.name == "nt":
        job = _WindowsJob()
        launch = {"creationflags": _CREATE_SUSPENDED}
    else:
        job = None
        launch = {"start_new_session": True}

    process = None
    attached = False
    original = None
    try:
        process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=stderr, env=environment, **launch)
        if job is not None:
            job.assign(process)
            attached = True
            _resume_windows(process)
        if not cancelled:
            return process.wait(timeout=timeout)
        deadline = monotonic() + timeout
        while not any(event.is_set() for event in cancelled):
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(args, timeout)
            try:
                return process.wait(timeout=min(0.1, remaining))
            except subprocess.TimeoutExpired:
                continue
        raise CancelledError()
    except BaseException as exc:
        original = exc
        raise
    finally:
        try:
            _stop(process, job, attached)
        except (OSError, subprocess.TimeoutExpired) as exc:
            if original is None:
                raise ProcessCleanupError(TERMINATION_NOTE) from exc
            original.add_note(TERMINATION_NOTE)
