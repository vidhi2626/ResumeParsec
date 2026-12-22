"""Streamed SHA-256 hashing and deterministic exact-duplicate grouping."""

from __future__ import annotations

import hashlib
from pathlib import Path

CHUNK_SIZE = 1024 * 1024  # 1 MiB


def compute_sha256(file_path: Path, chunk_size: int = CHUNK_SIZE) -> str:
    """Compute SHA-256 hex digest using streamed reads."""
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        while chunk := fh.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


class DuplicateTracker:
    """Track exact SHA-256 duplicates and assign deterministic canonical IDs."""

    def __init__(self) -> None:
        self._seen: dict[str, tuple[str, str]] = {}  # sha256 -> (group_id, canonical_rel_path)
        self._counter = 0

    def register(self, sha256: str, rel_path: str) -> tuple[str | None, bool]:
        """Register a file hash.

        Returns (duplicate_group_id, is_canonical).
        Unique files receive (None, True) until a second copy is encountered.
        """
        if sha256 in self._seen:
            group_id, _ = self._seen[sha256]
            return group_id, False

        self._counter += 1
        group_id = f"dup_{self._counter:05d}"
        self._seen[sha256] = (group_id, rel_path)
        return group_id, True
