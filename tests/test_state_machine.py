from __future__ import annotations

import pytest

from app.messaging.connection_state import (
	ConnectionState,
	CONNECTION_TRANSITIONS,
	is_valid_transition,
	validate_transition,
)

D = ConnectionState.DISCONNECTED
C = ConnectionState.CONNECTING
N = ConnectionState.CONNECTED
Q = ConnectionState.QR_REQUIRED
E = ConnectionState.ERROR


def test_valid_transitions():
	valid = {
		(D, C),
		(C, N),
		(C, Q),
		(C, E),
		(C, D),
		(Q, N),
		(Q, E),
		(Q, D),
		(N, D),
		(N, E),
		(E, C),
		(E, D),
	}
	for current, nxt in valid:
		assert is_valid_transition(current, nxt), f"{current}->{nxt} should be valid"


def test_prohibited_transitions_raise():
	invalid = {
		(D, N),
		(D, Q),
		(D, E),
		(Q, C),
		(N, C),
		(N, Q),
		(E, N),
		(E, Q),
		(C, C),  # duplicate connection rejected
	}
	for current, nxt in invalid:
		assert not is_valid_transition(current, nxt), f"{current}->{nxt} should be invalid"
		with pytest.raises(ValueError):
			validate_transition(current, nxt)


def test_same_state_noop_except_connecting():
	# Re-applying a non-CONNECTING state is a no-op and allowed.
	for state in (D, N, Q, E):
		assert is_valid_transition(state, state)
		validate_transition(state, state)  # must not raise
	assert not is_valid_transition(C, C)


def test_transition_table_contains_all_states():
	for state in ConnectionState:
		assert state in CONNECTION_TRANSITIONS


def test_error_to_connected_must_pass_through_connecting():
	assert not is_valid_transition(E, N)
	assert is_valid_transition(E, C)
	assert is_valid_transition(C, N)


def test_disconnected_to_connected_must_pass_through_connecting():
	assert not is_valid_transition(D, N)
	assert is_valid_transition(D, C)
	assert is_valid_transition(C, N)
