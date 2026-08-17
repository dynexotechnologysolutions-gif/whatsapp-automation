from __future__ import annotations

from enum import Enum

# WhatsApp connection state machine (Phase 8).
#
# DISCONNECTED → CONNECTING → CONNECTED | QR_REQUIRED | ERROR
#                CONNECTING → DISCONNECTED (abort)
# QR_REQUIRED → CONNECTED | ERROR | DISCONNECTED
# CONNECTED  → DISCONNECTED | ERROR
# ERROR      → CONNECTING | DISCONNECTED
#
# Disallowed (asserted by tests):
#   - DISCONNECTED → CONNECTED (must pass through CONNECTING)
#   - ERROR → CONNECTED without a new connection attempt
#   - CONNECTED → CONNECTING (must pass through DISCONNECTED)
#   - CONNECTING → CONNECTING (no duplicate connection operation)
#
# Same-state writes are treated as no-ops (never transitions), so
# QR_REQUIRED → QR_REQUIRED is allowed as a no-op (QR refresh) while
# CONNECTING → CONNECTING is rejected outright.
#
# RECOVERY_BLOCKED (ERROR after a shutdown timeout that could not confirm
# the previous browser thread terminated) is enforced by WhatsAppService,
# not by this table: no transition out of ERROR until restart.


class ConnectionState(str, Enum):
	DISCONNECTED = "DISCONNECTED"
	CONNECTING = "CONNECTING"
	CONNECTED = "CONNECTED"
	QR_REQUIRED = "QR_REQUIRED"
	ERROR = "ERROR"


CONNECTION_TRANSITIONS: dict[ConnectionState, frozenset[ConnectionState]] = {
	ConnectionState.DISCONNECTED: frozenset({ConnectionState.CONNECTING}),
	ConnectionState.CONNECTING: frozenset(
		{ConnectionState.CONNECTED, ConnectionState.QR_REQUIRED, ConnectionState.ERROR, ConnectionState.DISCONNECTED}
	),
	ConnectionState.QR_REQUIRED: frozenset({ConnectionState.CONNECTED, ConnectionState.ERROR, ConnectionState.DISCONNECTED}),
	ConnectionState.CONNECTED: frozenset({ConnectionState.DISCONNECTED, ConnectionState.ERROR}),
	ConnectionState.ERROR: frozenset({ConnectionState.CONNECTING, ConnectionState.DISCONNECTED}),
}


def is_valid_transition(current: ConnectionState, next_state: ConnectionState) -> bool:
	"""Return True when moving ``current`` to ``next_state`` is allowed.

	Re-applying the current status is a no-op and is always allowed,
	except CONNECTING -> CONNECTING (duplicate connection) which is
	rejected.
	"""
	if current == next_state:
		return current != ConnectionState.CONNECTING
	return next_state in CONNECTION_TRANSITIONS.get(current, frozenset())


def validate_transition(current: ConnectionState, next_state: ConnectionState) -> None:
	"""Raise a domain error unless the transition is allowed."""
	if not is_valid_transition(current, next_state):
		raise ValueError(f"Invalid connection state transition from {current.value} to {next_state.value}")
