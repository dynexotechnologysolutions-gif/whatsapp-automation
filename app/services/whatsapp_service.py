from __future__ import annotations

import threading
import time
from pathlib import Path

from app.config import AppSettings, load_settings, resolve_path
from app.messaging.connection_state import ConnectionState, validate_transition
from app.messaging.session_lock import SessionLockError, SessionLockHandle, acquire as acquire_session_lock
from app.messaging.whatsapp_web_connector import WhatsAppWebConnector
from app.utils.logger import get_logger

logger = get_logger("app.services.whatsapp_service")

_POLL_INTERVAL_S = 3.0
_QR_REFRESH_INTERVAL_S = 15.0


class WhatsAppService:
	"""Application-level owner of the WhatsApp Web connector lifecycle.

	This is the SOLE authority for application connection state. The
	connector/executor/transport only report results; only this service
	mutates ``ConnectionState``, the QR image, the error text, and the
	connection-op token.

	The service is a module-level singleton (process-scoped) so Streamlit
	reruns never create a second connector/executor/browser. It is never
	stored in ``st.session_state``.
	"""

	def __init__(
		self,
		settings: AppSettings | None = None,
		*,
		connector: WhatsAppWebConnector | None = None,
		disconnect_shutdown_timeout_s: float | None = None,
	) -> None:
		self._settings = settings or load_settings()
		self._connector_override = connector
		self._disconnect_shutdown_timeout_s = (
			disconnect_shutdown_timeout_s
			if disconnect_shutdown_timeout_s is not None
			else self._settings.disconnect_shutdown_timeout_s
		)
		self._lock = threading.Lock()
		self._connector: WhatsAppWebConnector | None = None
		self._session_lock: SessionLockHandle | None = None
		self._state = ConnectionState.DISCONNECTED
		self._qr_image: bytes | None = None
		self._error: str | None = None
		self._op_token = 0
		self._executor_not_terminated = False
		self._monitor_thread: threading.Thread | None = None

	@property
	def settings(self) -> AppSettings:
		return self._settings

	def get_connector(self) -> WhatsAppWebConnector:
		"""Return the current connector, creating a fresh one when none exists.

		A fresh connector (brand-new executor) is built per connection
		lifetime: a clean disconnect drops the old connector so a shut-down
		executor is never reused.
		"""
		with self._lock:
			if self._connector is None:
				if self._connector_override is not None:
					self._connector = self._connector_override.fresh()
				else:
					self._connector = WhatsAppWebConnector(
						session_dir=resolve_path(self._settings.whatsapp_session_dir),
						headless=self._settings.whatsapp_headless,
						send_timeout_s=self._settings.whatsapp_send_timeout_seconds,
						command_timeout_s=min(
							max(self._settings.whatsapp_connect_timeout_seconds, 15.0), 120.0
						),
					)
			return self._connector

	def state(self) -> ConnectionState:
		with self._lock:
			return self._state

	def qr_image(self) -> bytes | None:
		with self._lock:
			return self._qr_image

	def error(self) -> str | None:
		with self._lock:
			return self._error

	def clear_error(self) -> None:
		with self._lock:
			self._error = None

	def recovery_required(self) -> bool:
		"""True when a previous browser thread could not be confirmed stopped."""
		with self._lock:
			return self._executor_not_terminated

	def is_connected(self) -> bool:
		with self._lock:
			if self._state != ConnectionState.CONNECTED:
				return False
			connector = self._connector
		return connector is not None and connector.is_connected()

	def connect(self) -> bool:
		"""Synchronous browser startup; never waits for a human QR scan.
		"""
		with self._lock:
			logger.debug("Connecting... Current state: {self._state}")
			# ... existing code
			if self._executor_not_terminated:
				self._error = (
					"Previous browser session could not be stopped safely. "
					"Restart the application before reconnecting."
				)
				return False
			if self._state in (ConnectionState.CONNECTING, ConnectionState.CONNECTED):
				return self._state == ConnectionState.CONNECTED
			if self._session_lock is None:
				try:
					self._session_lock = acquire_session_lock(
						resolve_path(self._settings.whatsapp_session_dir)
					)
				except SessionLockError as exc:
					self._state = ConnectionState.ERROR
					self._error = str(exc)
					return False
			self._op_token += 1
			token = self._op_token
			validate_transition(ConnectionState.DISCONNECTED, ConnectionState.CONNECTING)
			self._state = ConnectionState.CONNECTING
			self._error = None
			logger.debug("State set to CONNECTING")

		connector = self.get_connector()
		logger.debug("Calling connector.connect()...")
		ok = connector.connect()
		logger.debug("connector.connect() returned: {ok}. Connector state: {connector.state}")

		with self._lock:
			if token != self._op_token:
				return False
			self._state = connector.state
			self._qr_image = connector.qr_bytes if connector.state == ConnectionState.QR_REQUIRED else None
			self._error = connector.error
			logger.debug("Service state updated to: {self._state}")

		if self._state == ConnectionState.QR_REQUIRED:
			logger.debug("State is QR_REQUIRED, starting monitor...")
			self._start_monitor()
		else:
			logger.debug("State is {self._state}, NOT starting monitor.")
		return self._state == ConnectionState.CONNECTED

	def check_login_poll(self) -> None:
		"""One short login poll (monitor/Refresh path)."""
		with self._lock:
			connector = self._connector
			if connector is None or self._state != ConnectionState.QR_REQUIRED:
				return
		try:
			logged_in, _qr = connector.check_login()
			if logged_in:
				logger.debug("Login detected! connector.check_login() returned True")
			else:
				logger.debug("Still waiting for login...")
		except Exception as e:
			logger.debug("Error during login poll: {e}")
			return
		if logged_in:
			with self._lock:
				if self._state == ConnectionState.QR_REQUIRED:
					self._state = ConnectionState.CONNECTED
					self._qr_image = None
					self._error = None

	def refresh_qr(self) -> bytes | None:
		"""Refresh the QR image; returns new bytes when changed."""
		with self._lock:
			connector = self._connector
			if connector is None or self._state != ConnectionState.QR_REQUIRED:
				return None
		try:
			return connector.capture_qr()
		except Exception:
			return None

	def disconnect(self) -> None:
		"""Close the browser session, stop the executor, release the lock.

		If the owner thread cannot be confirmed terminated, the service
		enters RECOVERY_BLOCKED: reconnection is refused until restart.
		"""
		with self._lock:
			self._op_token += 1
			connector = self._connector
			lock_handle = self._session_lock
			self._session_lock = None
			self._state = ConnectionState.DISCONNECTED
			self._qr_image = None
			self._error = None

		terminated = True
		if connector is not None:
			connector.disconnect()
			terminated = connector.shutdown(timeout_s=self._disconnect_shutdown_timeout_s)

		with self._lock:
			if terminated:
				self._connector = None
				self._executor_not_terminated = False
			else:
				self._executor_not_terminated = True

		if lock_handle is not None:
			lock_handle.release()

	def shutdown(self, timeout_s: float | None = None) -> None:
		"""Final teardown (process end / tests). Idempotent.

		When ``timeout_s`` is given it overrides the configured
		``disconnect_shutdown_timeout_s`` for the executor thread join. When
		omitted the configured default applies. The operation is safe to call
		multiple times.
		"""
		# ``disconnect`` already performs an idempotent connector/browser close
		# and executor join using the configured timeout; if a caller wants a
		# different bound, honor it for this call only.
		previous = self._disconnect_shutdown_timeout_s
		if timeout_s is not None:
			self._disconnect_shutdown_timeout_s = timeout_s
		try:
			self.disconnect()
		finally:
			self._disconnect_shutdown_timeout_s = previous

	def _start_monitor(self) -> None:
		with self._lock:
			if self._monitor_thread is not None and self._monitor_thread.is_alive():
				return
			token = self._op_token
			deadline = time.monotonic() + self._settings.whatsapp_connect_timeout_seconds

		def _monitor() -> None:
			last_qr_refresh = 0.0
			while True:
				time.sleep(_POLL_INTERVAL_S)
				with self._lock:
					if self._state != ConnectionState.QR_REQUIRED or token != self._op_token:
						return
				if time.monotonic() >= deadline:
					with self._lock:
						if self._state == ConnectionState.QR_REQUIRED and token == self._op_token:
							self._state = ConnectionState.ERROR
							self._error = "QR scan timed out."
					return
				self.check_login_poll()
				if time.monotonic() - last_qr_refresh >= _QR_REFRESH_INTERVAL_S:
					last_qr_refresh = time.monotonic()
					with self._lock:
						if self._state == ConnectionState.QR_REQUIRED and token == self._op_token:
							self.refresh_qr()

		thread = threading.Thread(target=_monitor, name="whatsapp-login-monitor", daemon=True)
		self._monitor_thread = thread
		thread.start()


_SERVICE: WhatsAppService | None = None
_SERVICE_LOCK = threading.Lock()


def get_whatsapp_service() -> WhatsAppService:
	"""Process-scoped singleton; stable across Streamlit reruns."""
	global _SERVICE
	with _SERVICE_LOCK:
		if _SERVICE is None:
			_SERVICE = WhatsAppService()
		return _SERVICE


def reset_whatsapp_service() -> None:
	"""Test helper: tear down and drop the process singleton."""
	global _SERVICE
	with _SERVICE_LOCK:
		service = _SERVICE
		_SERVICE = None
	if service is not None:
		service.shutdown()

