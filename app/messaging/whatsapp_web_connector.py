from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Callable

from app.messaging.base import MessagingConnector, SendResult
from app.messaging.browser_executor import (
	BrowserExecutor,
	BrowserSessionLost,
	ConnectResult,
	ExecutorError,
	ExecutorShutdown,
	SEND_UNKNOWN_MESSAGE,
)
from app.messaging.connection_state import ConnectionState
from app.messaging.transport import BrowserTransport, PlaywrightTransport
from app.utils.logger import get_logger

logger = get_logger("app.messaging.whatsapp_web_connector")

# E.164 basic shape: leading '+', country code, national number, digits only.
_E164_RE = re.compile(r"^\+[1-9]\d{6,14}$")


class WhatsAppWebConnector(MessagingConnector):
	"""Real WhatsApp Web connector via the single-owner BrowserExecutor.

	Implements the stable ``MessagingConnector`` contract. The connector owns
	exactly one ``BrowserExecutor`` and translates generic connector calls
	into short executor commands; every browser/Playwright operation executes
	on the executor's owner thread. It never touches Playwright objects
	directly and never creates a second executor.

	Connection is lazy: ``send_message`` triggers a connection when no usable
	session exists, so the ``CampaignWorker`` needs no ``connect()`` call.
	The connector reports state to the owning ``WhatsAppService``; it is a
	translator, not the application state authority.
	"""

	def __init__(
		self,
		transport_factory: Callable[[], BrowserTransport] | None = None,
		*,
		session_dir: str | Path = "./storage/sessions/whatsapp",
		headless: bool = False,
		command_timeout_s: float = 60.0,
		send_timeout_s: float = 45.0,
		executor: BrowserExecutor | None = None,
	) -> None:
		self._session_dir = Path(session_dir)
		self._headless = headless
		self._command_timeout_s = float(command_timeout_s)
		self._send_timeout_s = float(send_timeout_s)
		self._factory = transport_factory or (
			lambda: PlaywrightTransport(
				session_dir=self._session_dir,
				headless=self._headless,
				send_timeout_s=self._send_timeout_s,
			)
		)
		self._executor = executor
		self._started = False

		self._lock = threading.Lock()
		self._state = ConnectionState.DISCONNECTED
		self._qr_bytes: bytes | None = None
		self._error: str | None = None

	@property
	def state(self) -> ConnectionState:
		with self._lock:
			return self._state

	@property
	def qr_bytes(self) -> bytes | None:
		with self._lock:
			return self._qr_bytes

	@property
	def error(self) -> str | None:
		with self._lock:
			return self._error

	@property
	def executor(self) -> BrowserExecutor | None:
		return self._executor

	def fresh(self) -> WhatsAppWebConnector:
		"""Return a new connector sharing this connector's transport factory.

		Used after a clean disconnect so the next connection starts with a
		brand-new executor instead of reusing a shut-down one.
		"""
		return WhatsAppWebConnector(
			transport_factory=self._factory,
			session_dir=self._session_dir,
			headless=self._headless,
			command_timeout_s=self._command_timeout_s,
			send_timeout_s=self._send_timeout_s,
		)

	def set_state(self, state: ConnectionState, *, error: str | None = None) -> None:
		"""Let the owning service push the authoritative application state."""
		with self._lock:
			self._state = state
			if state != ConnectionState.QR_REQUIRED:
				self._qr_bytes = None
			if error is not None:
				self._error = error
			elif state == ConnectionState.CONNECTED:
				self._error = None

	def _set_result(self, state: ConnectionState, qr_bytes: bytes | None, error: str | None) -> None:
		with self._lock:
			self._state = state
			self._qr_bytes = qr_bytes if state == ConnectionState.QR_REQUIRED else None
			self._error = error

	def _ensure_executor(self) -> None:
		if self._executor is None:
			self._executor = BrowserExecutor(
				self._factory,
				command_timeout_s=self._command_timeout_s,
			)
		if not self._started:
			self._executor.start()
			self._started = True

	def connect(self) -> bool:
		"""Start/restore the browser session synchronously.

		Never waits for a human QR scan. Returns ``True`` only when the
		session is actually ready to send (logged in). When a QR scan is
		required the state becomes ``QR_REQUIRED`` and ``qr_bytes`` holds the
		latest image; the caller (WhatsAppService monitor) polls ``check_login``.
		"""
		self._ensure_executor()
		try:
			result: ConnectResult = self._executor.submit("connect", timeout_s=self._command_timeout_s)
		except BrowserSessionLost as exc:
			self._set_result(ConnectionState.ERROR, None, f"WhatsApp session lost: {exc}")
			return False
		except ExecutorShutdown:
			self._set_result(ConnectionState.ERROR, None, "WhatsApp is shutting down.")
			return False
		except ExecutorError as exc:
			self._set_result(ConnectionState.ERROR, None, str(exc))
			return False
		except TimeoutError:
			self._set_result(ConnectionState.ERROR, None, "Connection attempt timed out.")
			return False

		self._set_result(result.state, result.qr_bytes, result.error)
		return self._state == ConnectionState.CONNECTED

	def check_login(self) -> tuple[bool, bytes | None]:
		"""One short, bounded login poll on the owner thread."""
		self._ensure_executor()
		logger.debug("Submitting 'check_login' to executor...")
		logged_in, qr = self._executor.submit("check_login", timeout_s=15.0)
		logger.debug("'check_login' returned: logged_in=%s", logged_in)
		if logged_in:
			self._set_result(ConnectionState.CONNECTED, None, None)
		return logged_in, qr

	def capture_qr(self) -> bytes | None:
		"""Refresh the QR image (short command, no state transition)."""
		self._ensure_executor()
		qr = self._executor.submit("capture_qr", timeout_s=15.0)
		if qr is not None:
			with self._lock:
				self._qr_bytes = qr
		return qr

	def is_connected(self) -> bool:
		"""Cached readiness for worker gating. Never pings per call.

		Returns False when the state is not CONNECTED or the executor is dead.
		"""
		if self._executor is not None and self._executor.dead:
			return False
		return self._state == ConnectionState.CONNECTED

	def _digits(self, phone_number: str) -> str | None:
		"""Convert an E164 phone to the digits-only form WhatsApp links need.

		Non-E164 input is treated as a data error (returns None); the
		connector never performs a second regional normalization.
		"""
		clean = phone_number.strip()
		if _E164_RE.fullmatch(clean) is None:
			return None
		return clean[1:]

	def send_message(self, phone_number: str, message: str) -> SendResult:
		"""Send ``message`` to ``phone_number`` via the executor.

		Phone must be E164 (``+CCNNNNNNN``); anything else is a controlled
		data error, never silently reformatted. The send is one composite
		executor op (open chat -> type -> send -> verify) so messages can
		never interleave. An ambiguous/browser timeout yields a conservative
		failure and is NEVER automatically retried (duplicate-send safety).
		"""
		digits = self._digits(phone_number)
		if digits is None:
			return SendResult(success=False, error="Invalid phone: not E164")

		if not self.is_connected():
			if not self.connect():
				return SendResult(
					success=False,
					error=f"WhatsApp session not connected. {self._error or ''}".strip(),
				)

		try:
			result = self._executor.submit(
				"send",
				digits,
				message,
				timeout_s=self._send_timeout_s + 15.0,
			)
		except BrowserSessionLost as exc:
			self._set_result(ConnectionState.ERROR, None, "WhatsApp session lost")
			return SendResult(success=False, error="WhatsApp session lost")
		except ExecutorShutdown:
			return SendResult(success=False, error="WhatsApp session not connected.")
		except TimeoutError:
			return SendResult(success=False, error=SEND_UNKNOWN_MESSAGE)
		except ExecutorError as exc:
			return SendResult(success=False, error=str(exc))

		# A mid-send session loss is delivered as a SendResult (not raised);
		# reflect the now-dead executor in the connector state.
		if self._executor.dead:
			self._set_result(ConnectionState.ERROR, None, "WhatsApp session lost")

		return result

	def disconnect(self) -> None:
		"""Close the browser session (idempotent). The owner thread stays alive."""
		with self._lock:
			self._state = ConnectionState.DISCONNECTED
			self._qr_bytes = None
			self._error = None
		if self._executor is None or not self._started:
			return
		try:
			self._executor.submit("close", timeout_s=15.0)
		except (BrowserSessionLost, ExecutorShutdown, ExecutorError, TimeoutError):
			pass

	def shutdown(self, timeout_s: float = 10.0) -> bool:
		"""Stop the owner thread and confirm termination.

		Returns True only when the owner thread definitively terminated.
		"""
		if self._executor is None:
			return True
		return self._executor.shutdown(timeout_s=timeout_s)
