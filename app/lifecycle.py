from __future__ import annotations

import atexit
import signal
import threading
from typing import Callable

from app.utils.logger import get_logger

logger = get_logger("app.lifecycle")

# Idempotent guard: shutdown_application() must be safe to call repeatedly
# (from atexit, signal, and explicit user code) without duplicating cleanup.
_shutdown_lock = threading.Lock()
_shutdown_started = False

# Defaults mirror WhatsAppService's disconnect_shutdown_timeout_s default.
_DEFAULT_BROWSER_SHUTDOWN_TIMEOUT_S = 10.0
_DEFAULT_WORKER_JOIN_TIMEOUT_S = 30.0


def shutdown_application(
	*,
	worker_timeout_s: float | None = None,
	browser_timeout_s: float | None = None,
	_on_complete: Callable[[], None] | None = None,
) -> None:
	"""Centralized, idempotent application shutdown path.

	Ownership chain torn down in dependency order:

	    1. campaign worker threads (CampaignService)  -> cooperative stop
	    2. WhatsAppService (connector / executor / browser / session lock)

	Workers are stopped and joined first so that no message send is
	interrupted by browser teardown. A worker already mid-send finishes that
	one send (Python threads cannot be force-killed); the stop event then
	prevents any *new* job from starting. DeliveryState semantics from
	Phase 11.3 are untouched: an ambiguous (UNKNOWN) result is never
	converted into SENT and is never retried.

	Safe to call from atexit, signal handlers, or user code.
	"""
	global _shutdown_started
	with _shutdown_lock:
		if _shutdown_started:
			logger.debug("shutdown already in progress; ignoring duplicate call")
			return
		_shutdown_started = True

	logger.info("shutdown.start")

	# STEP 1: stop + join campaign worker threads.
	# Done before browser teardown so an in-flight send completes on a live
	# browser rather than being killed mid-submission.
	worker_still_alive = _stop_workers(worker_timeout_s)
	if worker_still_alive:
		logger.warning("shutdown continuing with %d worker thread(s) still alive", worker_still_alive)

	# STEP 2: tear down WhatsApp resources via the singleton service.
	# WhatsAppService.shutdown() is itself idempotent and skips resources it
	# does not own (e.g. no connector if connection was never attempted).
	_stop_whatsapp(browser_timeout_s)

	logger.info("shutdown.complete")
	if _on_complete is not None:
		try:
			_on_complete()
		except Exception:
			logger.exception("shutdown.on_complete callback raised")


def _stop_workers(timeout_s: float | None) -> int:
	"""Signal and join campaign worker threads. Returns count still alive."""
	try:
		from app.services.campaign_service import stop_all_workers
	except Exception:
		logger.debug("shutdown: no worker registry available")
		return 0
	try:
		return stop_all_workers(timeout_s=timeout_s if timeout_s is not None else _DEFAULT_WORKER_JOIN_TIMEOUT_S)
	except Exception:
		logger.exception("shutdown.worker_join error")
		return 1


def _stop_whatsapp(timeout_s: float | None) -> None:
	"""Shut down the WhatsAppService singleton (connector/browser/session).

	Uses the configured ``disconnect_shutdown_timeout_s`` by default; an
	explicit ``timeout_s`` overrides the executor-thread join bound for this
	call only. Idempotent and safe when no connector was ever created.
	"""
	try:
		from app.services.whatsapp_service import get_whatsapp_service
	except Exception:
		logger.debug("shutdown: WhatsAppService not importable")
		return
	try:
		service = get_whatsapp_service()
		if timeout_s is not None:
			logger.debug("shutdown.browser_close timeout=%.1fs", timeout_s)
		service.shutdown(timeout_s=timeout_s if timeout_s is not None else _DEFAULT_BROWSER_SHUTDOWN_TIMEOUT_S)
	except Exception:
		logger.exception("shutdown.browser_close error")


def install_shutdown_handlers(register_signals: bool = True) -> None:
	"""Register atexit (always) and signal handlers (optionally) exactly once.

	atexit is wired unconditionally because it is safe and idempotent; signal
	handlers are only installed for direct-script execution (``python app/main.py``)
	to avoid clashing with Streamlit's own signal handling when run under
	``streamlit run``.

	Isolated from import so tests that merely import the module are not
	affected; callers (app/main.py) invoke this explicitly.
	"""
	# atexit callbacks are best-effort; skip if the interpreter is already
	# tearing down (atexit has no public "exited" flag, so guard by attempting
	# registration inside a try/except).
	try:
		atexit.register(shutdown_application)
	except Exception:
		return

	if register_signals:
		_signal_handler = _make_signal_handler()
		for sig in (signal.SIGINT, signal.SIGTERM):
			try:
				signal.signal(sig, _signal_handler)
			except (ValueError, OSError):
				# Not in the main thread (e.g. Streamlit's watcher) -> skip.
				logger.debug("shutdown: could not register %s handler", sig.name)


def _make_signal_handler() -> Callable[[int, object], None]:
	def _handler(signum: int, _frame: object) -> None:
		logger.info("shutdown.signal_received signal=%d", signum)
		shutdown_application()
		# Restore default behavior so the process actually terminates after
		# cleanup (e.g. SIGINT should still interrupt).
		try:
			signal.signal(signum, signal.SIG_DFL)
		except (ValueError, OSError):
			pass
		raise KeyboardInterrupt(signum)

	return _handler


def reset_shutdown_state() -> None:
	"""Test helper: clear the idempotent flag so shutdown can run again."""
	global _shutdown_started
	with _shutdown_lock:
		_shutdown_started = False
