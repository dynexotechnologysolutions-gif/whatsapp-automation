from __future__ import annotations

import time
from typing import Callable

from app.messaging.base import MessagingConnector, SendResult, DeliveryState
from app.messaging.transport import TransportSessionLost


class FakeBrowserTransport:
	"""Programmable browser seam for Phase 8 tests.

	Records every operation in ``commands`` so tests can assert the exact
	command sequence (FIFO ordering, no send interleaving) without any
	Playwright dependency.
	"""

	def __init__(
		self,
		*,
		logged_in: bool = False,
		qr_bytes: bytes | None = b"QRDATA",
		send_verified: bool | Callable[[str], bool] = True,
		fail_open: Exception | None = None,
		open_chat_fails: bool = False,
		send_session_lost: bool = False,
		chat_ready: bool = True,
		login_flips_after_connect: bool | None = None,
		close_delay_s: float = 0.0,
		send_delay_s: float = 0.0,
		send_error: Exception | None = None,
		search_fails_for: set[str] | None = None,
	) -> None:
		self.logged_in = logged_in
		self.qr_bytes = qr_bytes
		self.send_verified = send_verified
		self.fail_open = fail_open
		self.open_chat_fails = open_chat_fails
		self.send_session_lost = send_session_lost
		self.chat_ready = chat_ready
		self.login_flips_after_connect = login_flips_after_connect
		self.close_delay_s = close_delay_s
		self.send_delay_s = send_delay_s
		self.send_error = send_error
		self.search_fails_for = set(search_fails_for or ())
		self.commands: list[tuple] = []
		self.opened = False
		self.closed = False
		self.login_checks = 0
		# Phase 12: counts how many messages needed the full /send deep-link
		# reload (i.e. the in-app chat switch was unavailable). 0 means the
		# same loaded WhatsApp Web page was reused for every message.
		self.deep_link_reloads = 0

	def open(self) -> None:
		self.commands.append(("open",))
		if self.fail_open is not None:
			raise self.fail_open
		self.opened = True

	def load_wa(self) -> None:
		self.commands.append(("load_wa",))

	def capture_qr(self) -> bytes | None:
		self.commands.append(("capture_qr",))
		return self.qr_bytes

	def is_logged_in(self) -> bool:
		self.commands.append(("is_logged_in",))
		self.login_checks += 1
		if self.login_flips_after_connect is not None and self.login_checks > 1:
			return self.login_flips_after_connect
		return self.logged_in

	def open_chat(self, phone_digits: str) -> None:
		if phone_digits in self.search_fails_for:
			# Mirrors the real transport falling back to the /send deep link
			# (a full page reload) when the in-app search has no match.
			self.commands.append(("open_chat_deep_link", phone_digits))
			self.deep_link_reloads += 1
		else:
			self.commands.append(("open_chat", phone_digits))
		if self.send_session_lost:
			raise TransportSessionLost("browser lost mid-send")
		if self.open_chat_fails:
			raise TransportSessionLost("chat navigation lost")

	def is_chat_ready(self) -> bool:
		self.commands.append(("is_chat_ready",))
		return self.chat_ready

	def type_message(self, message: str) -> None:
		self.commands.append(("type_message", message))

	def send_and_verify(self) -> SendResult:
		self.commands.append(("send_and_verify",))
		if self.send_delay_s:
			time.sleep(self.send_delay_s)
		if self.send_error is not None:
			raise self.send_error
		verifier = self.send_verified
		success = False
		if callable(verifier):
			success = bool(verifier(self.commands[-2][1] if len(self.commands) >= 2 else ""))
		else:
			success = bool(verifier)
		
		error = None if success else "Simulated send failure"
		delivery_state = DeliveryState.CONFIRMED if success else DeliveryState.FAILED
		return SendResult(success=success, error=error, delivery_state=delivery_state)

	def is_alive(self) -> bool:
		self.commands.append(("is_alive",))
		return self.opened and not self.closed

	def close(self) -> None:
		self.commands.append(("close",))
		if self.close_delay_s:
			time.sleep(self.close_delay_s)
		self.closed = True


class FakeTransportFactory:
	def __init__(self, transport: FakeBrowserTransport) -> None:
		self.transport = transport
		self.call_count = 0

	def __call__(self) -> FakeBrowserTransport:
		self.call_count += 1
		return self.transport


class FreshTransportFactory:
	"""Creates a brand-new FakeBrowserTransport per call and records them.

	Used to prove reconnect semantics: after a clean disconnect the next
	executor receives a genuinely new transport and the old one is closed
	and never reused.
	"""

	def __init__(self, make: Callable[[], FakeBrowserTransport] | None = None) -> None:
		self.make = make or (lambda: FakeBrowserTransport())
		self.created: list[FakeBrowserTransport] = []

	def __call__(self) -> FakeBrowserTransport:
		transport = self.make()
		self.created.append(transport)
		return transport


class ScriptedBrowserTransport(FakeBrowserTransport):
	"""Deterministic per-phone send scripting for integration tests.

	- ``fail_phones``: ``send_and_verify`` returns False (a controlled
	  send failure) — the executor survives and other jobs keep sending.
	- ``session_lost_phones``: ``open_chat`` raises ``TransportSessionLost``
	  (browser death mid-send) — the executor is marked dead.
	"""

	def __init__(
		self,
		*,
		fail_phones: set[str] | None = None,
		session_lost_phones: set[str] | None = None,
		**kwargs,
	) -> None:
		super().__init__(**kwargs)
		self.fail_phones = set(fail_phones or ())
		self.session_lost_phones = set(session_lost_phones or ())
		self._last_open_phone: str | None = None

	def open_chat(self, phone_digits: str) -> None:
		self._last_open_phone = phone_digits
		if phone_digits in self.session_lost_phones:
			self.commands.append(("open_chat", phone_digits))
			raise TransportSessionLost(f"browser lost for {phone_digits}")
		return super().open_chat(phone_digits)

	def send_and_verify(self) -> SendResult:
		if self._last_open_phone in self.fail_phones:
			self.commands.append(("send_and_verify",))
			return SendResult(success=False, error="Simulated fail phone", delivery_state=DeliveryState.FAILED)
		return super().send_and_verify()
