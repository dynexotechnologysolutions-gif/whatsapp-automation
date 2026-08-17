from __future__ import annotations

import threading
import time

import pytest

from app.messaging.base import SendResult
from app.messaging.browser_executor import BrowserExecutor, BrowserSessionLost, ExecutorShutdown
from app.messaging.connection_state import ConnectionState
from tests.fakes import FakeBrowserTransport, FreshTransportFactory


def _start(transport: FakeBrowserTransport, **kwargs) -> BrowserExecutor:
	executor = BrowserExecutor(FreshTransportFactory(make=lambda: transport), **kwargs)
	executor.start()
	return executor


def _with_executor(transport: FakeBrowserTransport, **kwargs):
	executor = _start(transport, **kwargs)
	try:
		yield executor
	finally:
		executor.shutdown(timeout_s=5.0)


def test_connect_command_reaches_transport():
	transport = FakeBrowserTransport(logged_in=False, qr_bytes=b"QR")
	for executor in _with_executor(transport):
		result = executor.submit("connect")
		assert result.state == ConnectionState.QR_REQUIRED
		assert result.qr_bytes == b"QR"
		assert transport.commands[:3] == [("open",), ("load_wa",), ("is_logged_in",)]
		assert ("capture_qr",) in transport.commands


def test_check_login_reaches_transport():
	transport = FakeBrowserTransport(logged_in=True)
	for executor in _with_executor(transport):
		logged_in, qr = executor.submit("check_login")
		assert logged_in is True
		assert qr is None
		assert transport.commands == [("is_logged_in",)]


def test_check_login_refreshes_qr_when_logged_out():
	transport = FakeBrowserTransport(logged_in=False, qr_bytes=b"QR")
	for executor in _with_executor(transport):
		logged_in, qr = executor.submit("check_login")
		assert logged_in is False
		assert qr == b"QR"
		assert ("capture_qr",) in transport.commands


def test_capture_qr_reaches_transport():
	transport = FakeBrowserTransport(qr_bytes=b"IMG")
	for executor in _with_executor(transport):
		assert executor.submit("capture_qr") == b"IMG"
		assert ("capture_qr",) in transport.commands


def test_send_command_reaches_transport_with_exact_values():
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	for executor in _with_executor(transport):
		result = executor.submit("send", "919876543210", "Hello Acme")
		assert isinstance(result, SendResult)
		assert result.success is True
		assert ("open_chat", "919876543210") in transport.commands
		assert ("type_message", "Hello Acme") in transport.commands
		assert ("send_and_verify",) in transport.commands
		assert ("is_chat_ready",) in transport.commands


def test_close_reaches_transport_and_closes_browser():
	transport = FakeBrowserTransport(logged_in=True)
	for executor in _with_executor(transport):
		executor.submit("connect")
		executor.submit("close")
		assert ("close",) in transport.commands
		assert transport.closed is True


def test_multiple_sends_execute_fifo_without_interleaving():
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	for executor in _with_executor(transport):
		results: list[SendResult] = []

		def send(payload: str) -> None:
			results.append(executor.submit("send", "919876543210", payload))

		threads = [threading.Thread(target=send, args=(payload,)) for payload in ("A", "B", "C")]
		for thread in threads:
			thread.start()
		for thread in threads:
			thread.join(timeout=10)
		assert all(result.success for result in results)

		blocks = [cmd for cmd in transport.commands if cmd[0] in ("open_chat", "is_chat_ready", "type_message", "send_and_verify")]
		expected = [
			("open_chat", "919876543210"),
			("is_chat_ready",),
			("type_message", "A"),
			("send_and_verify",),
			("open_chat", "919876543210"),
			("is_chat_ready",),
			("type_message", "B"),
			("send_and_verify",),
			("open_chat", "919876543210"),
			("is_chat_ready",),
			("type_message", "C"),
			("send_and_verify",),
		]
		assert blocks == expected  # FIFO order, no interleaving


def test_browser_session_loss_propagates_to_send_result_and_dead():
	transport = FakeBrowserTransport(logged_in=True, send_session_lost=True)
	executor = _start(transport)
	try:
		result = executor.submit("send", "919876543210", "hi")
		assert isinstance(result, SendResult)
		assert result.success is False
		assert "session lost" in (result.error or "").lower()
		assert executor.dead is True
		with pytest.raises(BrowserSessionLost):
			executor.submit("ping")
	finally:
		executor.shutdown(timeout_s=5.0)


def test_executor_does_not_self_recover_but_new_executor_reconnects():
	# Phase 8 decision: a dead executor is never reused; recovery always goes
	# through a brand-new executor after the old thread is confirmed dead.
	transport = FakeBrowserTransport(logged_in=True, send_session_lost=True)
	executor = _start(transport)
	executor.submit("send", "919876543210", "hi")
	assert executor.dead is True
	assert executor.shutdown(timeout_s=5.0) is True  # old thread terminated

	factory = FreshTransportFactory(make=lambda: FakeBrowserTransport(logged_in=True))
	new_executor = BrowserExecutor(factory)
	new_executor.start()
	try:
		result = new_executor.submit("connect")
		assert result.state == ConnectionState.CONNECTED
		assert factory.created[0] is not transport  # genuinely new browser
	finally:
		new_executor.shutdown(timeout_s=5.0)


def test_shutdown_is_safe_and_idempotent():
	transport = FakeBrowserTransport(logged_in=True)
	executor = _start(transport)
	assert executor.shutdown(timeout_s=5.0) is True
	assert executor.shutdown(timeout_s=5.0) is True  # idempotent
	with pytest.raises(ExecutorShutdown):
		executor.submit("ping")


def test_dead_executor_never_reused():
	transport = FakeBrowserTransport(logged_in=True, send_session_lost=True)
	executor = _start(transport)
	executor.submit("send", "919876543210", "hi")
	assert executor.dead is True
	with pytest.raises(BrowserSessionLost):
		executor.submit("ping")

	# A fresh executor requires a fresh browser transport (never the dead one).
	factory = FreshTransportFactory(make=lambda: FakeBrowserTransport(logged_in=True, send_verified=True))
	new_executor = BrowserExecutor(factory)
	new_executor.start()
	try:
		result = new_executor.submit("send", "919876543210", "again")
		assert result.success is True
		assert len(factory.created) == 1
	finally:
		new_executor.shutdown(timeout_s=5.0)
	executor.shutdown(timeout_s=5.0)


def test_caller_timeout_does_not_cancel_inflight_command():
	transport = FakeBrowserTransport(logged_in=True, send_delay_s=0.4)
	executor = _start(transport, command_timeout_s=10.0)
	try:
		assert executor.submit("connect").state == ConnectionState.CONNECTED
		with pytest.raises(TimeoutError):
			executor.submit("send", "919876543210", "slow", timeout_s=0.05)
		time.sleep(0.6)  # the in-flight send finishes on the owner thread
		assert not executor.dead
		assert executor.submit("ping") is True
	finally:
		executor.shutdown(timeout_s=5.0)
