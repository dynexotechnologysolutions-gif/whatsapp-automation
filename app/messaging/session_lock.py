from __future__ import annotations

import os
from pathlib import Path

try:  # pragma: no cover - platform dependent
	import msvcrt
except ImportError:  # pragma: no cover - platform dependent
	msvcrt = None  # type: ignore[assignment]

_LOCK_FILENAME = ".session.lock"
_LOCK_BYTES = 1


class SessionLockError(RuntimeError):
	"""Raised when the WhatsApp session directory is already in use."""


class SessionLockHandle:
	"""Process-level exclusive lock on a session directory.

	The OS releases the lock automatically when the owning process dies,
	so a crash never leaves the profile permanently locked.
	"""

	def __init__(self, path: Path, fd: int) -> None:
		self._path = path
		self._fd = fd
		self._released = False

	def release(self) -> None:
		"""Release the lock. Idempotent; safe to call multiple times."""
		if self._released:
			return
		self._released = True
		os.close(self._fd)

	@property
	def released(self) -> bool:
		return self._released


def acquire(path: str | Path) -> SessionLockHandle:
	"""Acquire an exclusive process-level lock on ``path``.

	Raises ``SessionLockError`` (user-facing message) when another process
	already holds the lock on the same session directory.
	"""
	directory = Path(path)
	try:
		directory.mkdir(parents=True, exist_ok=True)
		lock_file = directory / _LOCK_FILENAME
		fd = os.open(str(lock_file), os.O_CREAT | os.O_RDWR, 0o600)
	except (PermissionError, OSError) as exc:
		raise SessionLockError(f"Session directory is not usable: {directory}") from exc

	try:
		if msvcrt is not None:  # pragma: no cover - platform dependent
			msvcrt.locking(fd, msvcrt.LK_NBLCK, _LOCK_BYTES)
		else:  # pragma: no cover - POSIX fallback
			import fcntl

			fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
	except OSError as exc:
		os.close(fd)
		raise SessionLockError(
			"WhatsApp session directory is already in use by another application instance"
		) from exc

	return SessionLockHandle(lock_file, fd)
