from __future__ import annotations

from app.models import CampaignStatus

# Central campaign state machine.
#
# DRAFT   →  READY  →  RUNNING ⇄ PAUSED
#                    →  STOPPED
#          RUNNING → COMPLETED (terminal)
#
# STOPPED can be manually re-queued back to READY. COMPLETED is terminal.

CAMPAIGN_TRANSITIONS: dict[CampaignStatus, frozenset[CampaignStatus]] = {
	CampaignStatus.DRAFT: frozenset({CampaignStatus.READY}),
	CampaignStatus.READY: frozenset({CampaignStatus.RUNNING, CampaignStatus.STOPPED}),
	CampaignStatus.RUNNING: frozenset({CampaignStatus.PAUSED, CampaignStatus.STOPPED, CampaignStatus.COMPLETED}),
	CampaignStatus.PAUSED: frozenset({CampaignStatus.RUNNING, CampaignStatus.STOPPED}),
	CampaignStatus.STOPPED: frozenset({CampaignStatus.READY}),
	CampaignStatus.COMPLETED: frozenset(),
}


def is_valid_transition(current: CampaignStatus, next_status: CampaignStatus) -> bool:
	"""Return True when moving ``current`` to ``next_status`` is allowed.

	Re-applying the current status (e.g. READY -> READY) is treated as a
	no-op and is always allowed.
	"""
	if current == next_status:
		return True
	return next_status in CAMPAIGN_TRANSITIONS.get(current, frozenset())


def validate_transition(current: CampaignStatus, next_status: CampaignStatus) -> None:
	"""Raise a domain error unless the transition is allowed."""
	if not is_valid_transition(current, next_status):
		raise ValueError(f"Invalid campaign status transition from {current.value} to {next_status.value}")
