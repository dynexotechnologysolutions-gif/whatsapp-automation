from __future__ import annotations

import queue
import threading
from typing import Any, Callable

from app.messaging.base import SendResult
from app.messaging.connection_state import ConnectionState
from app.messaging.transport import BrowserTransport, TransportError, TransportSessionLost
from app.utils.logger import get_logger

logger = get_logger("app.messaging.browser_executor")


class ExecutorError(Exception):
	"""Base class for executor failures delivered to callers."""


class BrowserSessionLost(ExecutorError):
	"""The browser owner thread or the browser itself is gone."""


class ExecutorShutdown(ExecutorError):
	"""A command was submitted or dropped because the executor is shutting down."""


class ConnectResult:
	"""Outcome of the composite ``connect`` op."""

	__slots__ = ("state", "qr_bytes", "error")

	def __init__(self, state: ConnectionState, qr_bytes: bytes | None = None, error: str | None = None) -> None:
		self.state = state
		self.qr_bytes = qr_bytes
		self.error = error


class _Command:
	__slots__ = ("op", "args", "event", "result", "error")

	def __init__(self, op: str, args: tuple) -> None:
		self.op = op
		self.args = args
		self.event = threading.Event()
		self.result: Any = None
		self.error: ExecutorError | None = None

	def complete(self, result: Any) -> None:
		self.result = result
		self.event.set()

	def fail(self, error: ExecutorError) -> None:
		self.error = error
		self.event.set()


_STOP_SENTINEL = object()

SEND_UNKNOWN_MESSAGE = (
	"Send timed out after submission attempt; delivery status unknown. Not automatically retried."
)


class BrowserExecutor:
	"""Single-owner browser thread with a FIFO command queue.

	Synchronous Playwright objects are not thread-safe, so ALL browser
	operations run on exactly one dedicated owner thread. Other threads
	submit short, bounded commands via :meth:`submit` and block for the
	result. A Python ``Lock`` around Playwright objects is NOT used:
	ownership is the model, and the FIFO queue makes interleaving of
	composite sends structurally impossible.
	"""

	def __init__(self, transport_factory: Callable[[], BrowserTransport], command_timeout_s: float = 60.0) -> None:
		self._factory = transport_factory
		self._command_timeout_s = float(command_timeout_s)
		self._queue: queue.Queue = queue.Queue()
		self._lock = threading.Lock()
		self._thread: threading.Thread | None = None
		self._dead = False
		self._fatal_error: str | None = None
		self._shutdown_requested = False
		self._finished = False
		self._opened = False

	def start(self) -> None:
		"""Spawn the owner thread. The transport is instantiated on that thread."""
		with self._lock:
			if self._thread is not None:
				raise RuntimeError("BrowserExecutor has already been started")
			thread = threading.Thread(target=self._run_loop, name="whatsapp-browser", daemon=True)
			self._thread = thread
		thread.start()

	def submit(self, op: str, *args: Any, timeout_s: float | None = None) -> Any:
		"""Enqueue a command and block until it completes.

		- On caller-side timeout a ``TimeoutError`` is raised but the command
		  is never cancelled mid-flight: it finishes on the owner thread and
		  queued commands wait their turn (single-thread ownership preserved).
		- Raises ``BrowserSessionLost`` when the browser/thread is gone.
		- Raises ``ExecutorShutdown`` when the executor is shutting down.
		"""
		with self._lock:
			if self._dead:
				raise BrowserSessionLost(self._fatal_error or "Browser session lost")
			if self._shutdown_requested or self._finished:
				raise ExecutorShutdown("Executor is shutting down")
			thread = self._thread
		if thread is None or not thread.is_alive():
			raise BrowserSessionLost("Browser executor is not running")

		command = _Command(op, args)
		self._queue.put(command)
		if not command.event.wait(timeout_s if timeout_s is not None else self._command_timeout_s):
			raise TimeoutError(
				f"Command {op} timed out after {timeout_s if timeout_s is not None else self._command_timeout_s}s"
			)
		if command.error is not None:
			raise command.error
		return command.result

	def shutdown(self, timeout_s: float = 10.0) -> bool:
		"""Stop the owner thread and close the browser. Idempotent.

		The in-flight command (if any) finishes first; commands still queued
		are dropped with ``ExecutorShutdown``. Returns ``True`` when the
		owner thread terminated within the bound.
		"""
		with self._lock:
			thread = self._thread
			if thread is None:
				return True
			self._shutdown_requested = True
		self._queue.put(_STOP_SENTINEL)
		thread.join(timeout_s)
		terminated = not thread.is_alive()
		if terminated:
			with self._lock:
				self._finished = True
		return terminated

	def _run_loop(self) -> None:
		try:
			transport = self._factory()
		except Exception as exc:
			self._die(f"Transport could not be created: {exc}")
			return

		while True:
			item = self._queue.get()
			if item is _STOP_SENTINEL:
				break
			if self._shutdown_requested:
				item.fail(ExecutorShutdown("Executor is shutting down"))
				continue
			try:
				self._dispatch(item, transport)
			except BrowserSessionLost as exc:
				self._die(str(exc))
				return

		self._close(transport)

	def _dispatch(self, item: _Command, transport: BrowserTransport) -> None:
		op = item.op
		try:
			if op == "connect":
				result = self._op_connect(transport)
			elif op == "check_login":
				result = self._op_check_login(transport)
			elif op == "capture_qr":
				result = transport.capture_qr()
			elif op == "ping":
				result = transport.is_alive()
			elif op == "send":
				phone_digits, message = item.args
				result = self._op_send(transport, phone_digits, message)
			elif op == "close":
				self._close(transport)
				result = None
			else:
				raise ExecutorError(f"Unknown op: {op}")
		except TransportSessionLost as exc:
			# Mid-send session loss becomes a controlled failure; the browser
			# is gone, so the executor is marked dead.
			if op == "send":
				item.complete(SendResult(success=False, error=f"WhatsApp session lost: {exc}"))
			else:
				item.fail(BrowserSessionLost(str(exc)))
			raise BrowserSessionLost(str(exc)) from exc
		except TransportError as exc:
			item.fail(ExecutorError(str(exc)))
			return
		except ExecutorError as exc:
			item.fail(exc)
			return
		except Exception as exc:
			item.fail(ExecutorError(f"{type(exc).__name__}: {exc}"))
			return
		else:
			item.complete(result)

	def _op_connect(self, transport: BrowserTransport) -> ConnectResult:
		try:
			if not self._opened:
				logger.debug("Opening transport...")
				transport.open()
				self._opened = True
			logger.debug("Loading WA...")
			transport.load_wa()
			if transport.is_logged_in():
				logger.debug("Already logged in!")
				return ConnectResult(state=ConnectionState.CONNECTED)
			logger.debug("Not logged in, capturing QR...")
			qr = transport.capture_qr()
			return ConnectResult(state=ConnectionState.QR_REQUIRED, qr_bytes=qr)
		except TransportSessionLost as exc:
			return ConnectResult(state=ConnectionState.ERROR, error=str(exc))
		except TransportError as exc:
			return ConnectResult(state=ConnectionState.ERROR, error=str(exc))
		except Exception as exc:
			return ConnectResult(state=ConnectionState.ERROR, error=f"{type(exc).__name__}: {exc}")

	def _op_check_login(self, transport: BrowserTransport) -> tuple[bool, bytes | None]:
		logged_in = transport.is_logged_in()
		qr = None if logged_in else transport.capture_qr()
		return logged_in, qr

	def _op_send(self, transport: BrowserTransport, phone_digits: str, message: str) -> SendResult:
		logger.debug("_op_send: opening chat...")
		transport.open_chat(phone_digits)
		if not transport.is_chat_ready():
			logger.debug("_op_send: chat not ready")
			return SendResult(success=False, error=f"Chat did not open for {phone_digits}")
		logger.debug("_op_send: chat ready, typing message...")
		transport.type_message(message)
		logger.debug("_op_send: message typed, verifying send...")
		
		# Now returns SendResult directly
		return transport.send_and_verify()

	def _close(self, transport: BrowserTransport) -> None:
		try:
			transport.close()
		except Exception:
			pass

	@property
	def dead(self) -> bool:
		"""True when the browser/thread was lost and cannot be reused."""
		with self._lock:
			return self._dead

	def _die(self, error: str) -> None:
		with self._lock:
			self._dead = True
			self._fatal_error = error
		self._drain(error)

	def _drain(self, error: str) -> None:
		while True:
			try:
				item = self._queue.get_nowait()
			except queue.Empty:
				return
			if item is _STOP_SENTINEL:
				continue
			item.fail(BrowserSessionLost(error))

