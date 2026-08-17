from __future__ import annotations

from enum import Enum


class CampaignStatus(str, Enum):
	DRAFT = "DRAFT"
	READY = "READY"
	RUNNING = "RUNNING"
	PAUSED = "PAUSED"
	STOPPED = "STOPPED"
	COMPLETED = "COMPLETED"


class MessageStatus(str, Enum):
	PENDING = "PENDING"
	QUEUED = "QUEUED"
	SENDING = "SENDING"
	SENT = "SENT"
	FAILED = "FAILED"
	SKIPPED = "SKIPPED"
	CANCELLED = "CANCELLED"


__all__ = ["CampaignStatus", "MessageStatus"]
