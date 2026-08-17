from __future__ import annotations

import pytest

from app.messaging.session_lock import SessionLockError, acquire


def test_acquire_and_release(tmp_path):
	handle = acquire(tmp_path)
	assert not handle.released
	assert (tmp_path / ".session.lock").exists()
	handle.release()
	assert handle.released


def test_second_acquire_fails(tmp_path):
	handle = acquire(tmp_path)
	assert handle is not None
	with pytest.raises(SessionLockError) as exc_info:
		acquire(tmp_path)
	assert "already in use" in str(exc_info.value)
	handle.release()


def test_reacquire_after_release(tmp_path):
	handle = acquire(tmp_path)
	handle.release()
	second = acquire(tmp_path)
	assert second is not None
	second.release()


def test_release_idempotent(tmp_path):
	handle = acquire(tmp_path)
	handle.release()
	handle.release()  # must not raise
	assert handle.released


def test_lock_clears_after_process_handle_close(tmp_path):
	handle = acquire(tmp_path)
	handle.release()
	# After release the OS lock is free; a new acquire works.
	reacquired = acquire(tmp_path)
	reacquired.release()


def test_creates_missing_directory(tmp_path):
	target = tmp_path / "nested" / "whatsapp"
	handle = acquire(target)
	assert target.is_dir()
	handle.release()


def test_failure_cleanup_when_directory_is_a_file(tmp_path):
	blocker = tmp_path / "blocker"
	blocker.write_text("x")
	with pytest.raises(SessionLockError):
		acquire(blocker)
