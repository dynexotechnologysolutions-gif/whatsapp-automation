from __future__ import annotations

import time

import pytest

from app.messaging.base import SendResult
from app.messaging.browser_executor import (
	BrowserExecutor,
	BrowserSessionLost,
	ConnectResult,
	ExecutorError,
	ExecutorShutdown,
)
from app.messaging.connection_state import ConnectionState
from app.messaging.transport import TransportSessionLost
from tests.fakes import FakeBrowserTransport, FakeTransportFactory


def _executor(transport: FakeBrowserTransport, command_timeout_s: float = 60.0) -> tuple[BrowserExecutor, FakeTransportFactory]:
	factory = FakeTransportFactory(transport)
	executor = BrowserExecutor(factory, command_timeout_s=command_timeout_s)
	executor.start()
	return executor, factory


def test_start_spawns_owner_thread():
	transport = FakeBrowserTransport()
	factory = FakeTransportFactory(transport)
	executor = BrowserExecutor(factory)
	executor.start()
	assert executor._thread is not None
	assert executor._thread.name == "whatsapp-browser"
	executor.shutdown(timeout_s=5)


def test_transport_created_once_on_owner_thread():
	transport = FakeBrowserTransport(logged_in=True)
	executor, factory = _executor(transport)
	result = executor.submit("connect", timeout_s=10)
	assert factory.call_count == 1
	assert isinstance(result, ConnectResult)
	assert result.state == ConnectionState.CONNECTED
	executor.submit("ping", timeout_s=5)
	assert factory.call_count == 1
	executor.shutdown(timeout_s=5)


def test_connect_qr_required():
	transport = FakeBrowserTransport(logged_in=False, qr_bytes=b"QR")
	executor, _ = _executor(transport)
	result = executor.submit("connect", timeout_s=10)
	assert result.state == ConnectionState.QR_REQUIRED
	assert result.qr_bytes == b"QR"
	executor.shutdown(timeout_s=5)


def test_connect_launch_failure():
	transport = FakeBrowserTransport(fail_open=RuntimeError("no chromium"))
	executor, _ = _executor(transport)
	result = executor.submit("connect", timeout_s=10)
	assert result.state == ConnectionState.ERROR
	assert result.error is not None
	executor.shutdown(timeout_s=5)


def test_commands_execute_fifo():
	transport = FakeBrowserTransport(logged_in=False, qr_bytes=b"QR", send_verified=True, chat_ready=True)
	executor, _ = _executor(transport)
	executor.submit("connect", timeout_s=10)
	executor.submit("check_login", timeout_s=10)
	executor.submit("capture_qr", timeout_s=10)
	executor.submit("ping", timeout_s=10)
	result = executor.submit("send", "919876543210", "hello", timeout_s=10)
	assert result.success is True
	ops = [cmd[0] for cmd in transport.commands]
	assert ops.index("open") < ops.index("load_wa")
	assert ops.index("load_wa") < ops.index("is_logged_in")
	# send is one composite unit, never interleaved
	send_start = ops.index("open_chat")
	assert ops[send_start : send_start + 4] == ["open_chat", "is_chat_ready", "type_message", "send_and_verify"]
	executor.shutdown(timeout_s=5)


def test_no_send_interleaving_two_sends():
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	executor, _ = _executor(transport)
	executor.submit("connect", timeout_s=10)
	executor.submit("send", "1111111111", "A", timeout_s=10)
	executor.submit("send", "2222222222", "B", timeout_s=10)
	ops = [cmd[0] for cmd in transport.commands]
	a = ops.index("open_chat")
	assert ops[a : a + 4] == ["open_chat", "is_chat_ready", "type_message", "send_and_verify"]
	b = ops.index("open_chat", a + 1)
	assert ops[b : b + 4] == ["open_chat", "is_chat_ready", "type_message", "send_and_verify"]
	executor.shutdown(timeout_s=5)


def test_send_timeout_returns_unknown_failure():
	transport = FakeBrowserTransport(logged_in=True, chat_ready=True, send_verified=False)
	executor, _ = _executor(transport)
	executor.submit("connect", timeout_s=10)
	result = executor.submit("send", "919876543210", "hi", timeout_s=10)
	assert isinstance(result, SendResult)
	assert result.success is False
	assert "simulated" in result.error.lower()
	executor.shutdown(timeout_s=5)


def test_send_chat_not_ready():
	transport = FakeBrowserTransport(logged_in=True, chat_ready=False)
	executor, _ = _executor(transport)
	executor.submit("connect", timeout_s=10)
	result = executor.submit("send", "919876543210", "hi", timeout_s=10)
	assert result.success is False
	assert "did not open" in result.error
	executor.shutdown(timeout_s=5)


def test_caller_timeout_does_not_cancel_inflight():
	transport = FakeBrowserTransport(logged_in=True, chat_ready=True, send_verified=True, send_delay_s=0.4)
	executor, _ = _executor(transport)
	executor.submit("connect", timeout_s=10)
	with pytest.raises(TimeoutError):
		executor.submit("send", "919876543210", "slow", timeout_s=0.05)
	time.sleep(0.6)
	# The command completed anyway; transport processed the full composite.
	ops = [cmd[0] for cmd in transport.commands]
	assert "open_chat" in ops and "send_and_verify" in ops
	executor.shutdown(timeout_s=5)


def test_browser_session_lost_mid_send():
	transport = FakeBrowserTransport(logged_in=True, send_session_lost=True)
	executor, _ = _executor(transport)
	executor.submit("connect", timeout_s=10)
	result = executor.submit("send", "919876543210", "hi", timeout_s=10)
	assert result.success is False
	assert "session lost" in result.error.lower()
	executor.shutdown(timeout_s=5)


def test_dead_executor_raises_browser_session_lost():
	transport = FakeBrowserTransport(logged_in=True, send_session_lost=True)
	executor, _ = _executor(transport)
	executor.submit("connect", timeout_s=10)
	executor.submit("send", "919876543210", "hi", timeout_s=10)
	with pytest.raises(BrowserSessionLost):
		executor.submit("ping", timeout_s=5)
	executor.shutdown(timeout_s=5)


def test_close_op_and_shutdown_idempotent():
	transport = FakeBrowserTransport()
	executor, _ = _executor(transport)
	executor.submit("close", timeout_s=10)
	assert transport.closed
	assert executor.shutdown(timeout_s=5) is True
	assert executor.shutdown(timeout_s=5) is True
	assert executor.shutdown(timeout_s=5) is True


def test_submit_after_shutdown_raises():
	transport = FakeBrowserTransport()
	executor, _ = _executor(transport)
	assert executor.shutdown(timeout_s=5) is True
	with pytest.raises(ExecutorShutdown):
		executor.submit("ping", timeout_s=5)


def test_queued_commands_dropped_on_shutdown():
	transport = FakeBrowserTransport(logged_in=True, chat_ready=True, send_verified=True)
	executor, _ = _executor(transport)
	executor.submit("connect", timeout_s=10)
	executor.shutdown(timeout_s=5)
	assert executor._finished


def test_shutdown_waiting_for_inflight_send():
	transport = FakeBrowserTransport(logged_in=True, chat_ready=True, send_verified=True)
	executor, _ = _executor(transport)
	executor.submit("connect", timeout_s=10)
	executor.submit("send", "919876543210", "in flight", timeout_s=10)
	terminated = executor.shutdown(timeout_s=5)
	assert terminated is True
	assert "send_and_verify" in [cmd[0] for cmd in transport.commands]


def test_shutdown_timeout_returns_false_when_close_blocks():
	transport = FakeBrowserTransport(close_delay_s=2.0)
	executor, _ = _executor(transport)
	started = time.monotonic()
	terminated = executor.shutdown(timeout_s=0.2)
	elapsed = time.monotonic() - started
	assert terminated is False
	assert elapsed < 1.5
	# eventually finishes on its own
	time.sleep(2.5)
	assert executor.shutdown(timeout_s=1) is True


def test_unknown_op_fails():
	transport = FakeBrowserTransport()
	executor, _ = _executor(transport)
	with pytest.raises(ExecutorError):
		executor.submit("bogus", timeout_s=5)
	executor.shutdown(timeout_s=5)


def test_transport_session_lost_on_send_marks_dead():
	transport = FakeBrowserTransport(logged_in=True, open_chat_fails=True)
	executor, _ = _executor(transport)
	executor.submit("connect", timeout_s=10)
	result = executor.submit("send", "919876543210", "hi", timeout_s=10)
	assert isinstance(result, SendResult)
	assert result.success is False
	assert executor.dead
	with pytest.raises(BrowserSessionLost):
		executor.submit("ping", timeout_s=5)
	executor.shutdown(timeout_s=5)
