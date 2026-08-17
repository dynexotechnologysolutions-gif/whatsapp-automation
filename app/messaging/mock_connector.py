from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from app.messaging.base import MessagingConnector, SendResult


@dataclass(slots=True)
class SendRecord:
	phone_number: str
	message: str
	success: bool
	message_id: str | None = None


class MockConnector(MessagingConnector):
	"""Deterministic fake connector used by tests and the Phase 6 worker.

	Records every send call so tests can assert the exact phone/message
	payloads. Failures are controlled per phone number (``fail_on``) or
	for every call (``fail_all``).
	"""

	def __init__(self, fail_on: Iterable[str] | None = None, fail_all: bool = False) -> None:
		self._fail_on = set(fail_on or ())
		self._fail_all = fail_all
		self.calls: list[SendRecord] = []

	@property
	def sent_count(self) -> int:
		return sum(1 for call in self.calls if call.success)

	@property
	def sent_phone_numbers(self) -> list[str]:
		return [call.phone_number for call in self.calls if call.success]

	def connect(self) -> bool:
		return True

	def is_connected(self) -> bool:
		return True

	def send_message(self, phone_number: str, message: str) -> SendResult:
		failed = self._fail_all or phone_number in self._fail_on
		message_id = None if failed else f"mock-{len(self.calls) + 1}"
		self.calls.append(
			SendRecord(
				phone_number=phone_number,
				message=message,
				success=not failed,
				message_id=message_id,
			)
		)
		if failed:
			return SendResult(success=False, error=f"Simulated failure for {phone_number}")
		return SendResult(success=True, message_id=message_id)

	def disconnect(self) -> None:
		pass
