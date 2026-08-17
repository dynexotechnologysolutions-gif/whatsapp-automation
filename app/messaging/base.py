from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum, auto

class DeliveryState(Enum):
    CONFIRMED = auto()
    FAILED = auto()
    UNKNOWN = auto()

@dataclass(slots=True)
class SendResult:
    success: bool
    message_id: str | None = None
    error: str | None = None
    delivery_state: DeliveryState = DeliveryState.UNKNOWN



class MessagingConnector(ABC):
	"""Stable messaging boundary.

	The worker depends only on this interface — never on a concrete
	connector. The WhatsApp Web connector (Phase 8) and any future API
	connector must implement the same four methods.
	"""

	@abstractmethod
	def connect(self) -> bool:
		"""Establish the session; return True when ready to send."""

	@abstractmethod
	def is_connected(self) -> bool:
		"""Return True when the session is still usable."""

	@abstractmethod
	def send_message(self, phone_number: str, message: str) -> SendResult:
		"""Deliver ``message`` to ``phone_number`` and report the outcome."""

	@abstractmethod
	def disconnect(self) -> None:
		"""Tear down the session cleanly."""
