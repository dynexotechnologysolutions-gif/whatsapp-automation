from __future__ import annotations

import pytest

from app.messaging.base import SendResult
from app.messaging.connection_state import ConnectionState
from app.messaging.transport import TransportError
from app.messaging.whatsapp_web_connector import WhatsAppWebConnector
from tests.fakes import FakeBrowserTransport, FreshTransportFactory, ScriptedBrowserTransport


def _shared_connector(transport: FakeBrowserTransport, **kwargs) -> WhatsAppWebConnector:
	from tests.fakes import FakeTransportFactory

	return WhatsAppWebConnector(FakeTransportFactory(transport), session_dir="./storage/sessions/whatsapp", **kwargs)


def test_connect_disconnected_to_qr_required_result():
	transport = FakeBrowserTransport(logged_in=False, qr_bytes=b"QR")
	connector = _shared_connector(transport, command_timeout_s=10.0)
	try:
		assert connector.state == ConnectionState.DISCONNECTED
		assert connector.connect() is False
		assert connector.state == ConnectionState.QR_REQUIRED
		assert connector.qr_bytes == b"QR"
	finally:
		connector.shutdown(timeout_s=5.0)


def test_authenticated_result_and_connected_state():
	transport = FakeBrowserTransport(logged_in=True)
	connector = _shared_connector(transport, command_timeout_s=10.0)
	try:
		assert connector.connect() is True
		assert connector.state == ConnectionState.CONNECTED
		assert connector.is_connected() is True
	finally:
		connector.shutdown(timeout_s=5.0)


def test_qr_login_then_authenticated():
	transport = FakeBrowserTransport(logged_in=False, qr_bytes=b"QR", login_flips_after_connect=True)
	connector = _shared_connector(transport, command_timeout_s=10.0)
	try:
		assert connector.connect() is False
		assert connector.state == ConnectionState.QR_REQUIRED
		logged_in, _qr = connector.check_login()
		assert logged_in is True
		assert connector.state == ConnectionState.CONNECTED
		assert connector.qr_bytes is None  # stale QR cleared after login
	finally:
		connector.shutdown(timeout_s=5.0)


def test_repeated_connect_is_safe_and_keeps_single_executor():
	transport = FakeBrowserTransport(logged_in=True)
	from tests.fakes import FakeTransportFactory

	factory = FakeTransportFactory(transport)
	connector = WhatsAppWebConnector(factory, session_dir="./storage/sessions/whatsapp", command_timeout_s=10.0)
	try:
		assert connector.connect() is True
		executor = connector.executor
		assert connector.connect() is True
		assert connector.executor is executor  # never a second executor
		assert factory.call_count == 1  # never a second transport/browser
	finally:
		connector.shutdown(timeout_s=5.0)


def test_send_exact_values_reach_transport():
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	connector = _shared_connector(transport, command_timeout_s=10.0)
	try:
		connector.connect()
		result = connector.send_message("+919876543210", "Hello Acme")
		assert result.success is True
		assert ("open_chat", "919876543210") in transport.commands
		assert ("type_message", "Hello Acme") in transport.commands
		assert ("send_and_verify",) in transport.commands
	finally:
		connector.shutdown(timeout_s=5.0)


def test_send_failure_translates_to_send_result_false():
	transport = FakeBrowserTransport(logged_in=True, chat_ready=True, send_verified=False)
	connector = _shared_connector(transport, command_timeout_s=10.0)
	try:
		connector.connect()
		result = connector.send_message("+919876543210", "hi")
		assert isinstance(result, SendResult)
		assert result.success is False
		assert connector.state == ConnectionState.CONNECTED  # controlled failure, browser alive
	finally:
		connector.shutdown(timeout_s=5.0)


def test_controlled_timeout_error_translates_to_failure():
	transport = FakeBrowserTransport(logged_in=True, chat_ready=True, send_error=TransportError("send timed out"))
	connector = _shared_connector(transport, command_timeout_s=10.0)
	try:
		connector.connect()
		result = connector.send_message("+919876543210", "hi")
		assert result.success is False
		assert "timed out" in (result.error or "").lower()
		assert connector.executor is not None and not connector.executor.dead
	finally:
		connector.shutdown(timeout_s=5.0)


def test_session_loss_translated_to_failure_and_error_state():
	transport = ScriptedBrowserTransport(logged_in=True, session_lost_phones={"919876543210"})
	connector = _shared_connector(transport, command_timeout_s=10.0)
	try:
		connector.connect()
		result = connector.send_message("+919876543210", "hi")
		assert result.success is False
		assert "session lost" in (result.error or "").lower()
		assert connector.state == ConnectionState.ERROR
		assert connector.is_connected() is False
	finally:
		connector.shutdown(timeout_s=5.0)


def test_disconnect_closes_browser_and_state_becomes_disconnected():
	transport = FakeBrowserTransport(logged_in=True)
	connector = _shared_connector(transport, command_timeout_s=10.0)
	executor = None
	try:
		connector.connect()
		executor = connector.executor
		connector.disconnect()
		assert connector.state == ConnectionState.DISCONNECTED
		assert connector.is_connected() is False
		assert transport.closed is True
	finally:
		if executor is not None:
			executor.shutdown(timeout_s=5.0)


def test_repeated_disconnect_is_safe():
	transport = FakeBrowserTransport(logged_in=True)
	connector = _shared_connector(transport, command_timeout_s=10.0)
	executor = None
	try:
		connector.connect()
		executor = connector.executor
		connector.disconnect()
		connector.disconnect()
		connector.disconnect()
		assert connector.state == ConnectionState.DISCONNECTED
	finally:
		if executor is not None:
			executor.shutdown(timeout_s=5.0)


def test_disconnect_shuts_down_executor():
	transport = FakeBrowserTransport(logged_in=True)
	connector = _shared_connector(transport, command_timeout_s=10.0)
	connector.connect()
	executor = connector.executor
	connector.disconnect()
	assert connector.shutdown(timeout_s=5.0) is True
	assert executor._thread is not None and not executor._thread.is_alive()


def test_reconnect_uses_fresh_executor_and_never_reuses_old():
	factory = FreshTransportFactory(make=lambda: FakeBrowserTransport(logged_in=True, send_verified=True))
	connector = WhatsAppWebConnector(factory, session_dir="./storage/sessions/whatsapp", command_timeout_s=10.0)
	connector.connect()
	old_executor = connector.executor
	old_transport = factory.created[0]
	assert connector.send_message("+919876543210", "first") is not None

	connector.disconnect()
	connector.shutdown(timeout_s=5.0)
	assert old_transport.closed is True

	fresh = connector.fresh()
	assert fresh.executor is None
	assert fresh.connect() is True
	assert fresh.executor is not old_executor  # brand-new executor
	assert len(factory.created) == 2
	assert factory.created[1] is not old_transport  # brand-new browser
	assert factory.created[1].closed is False

	fresh.disconnect()
	fresh.shutdown(timeout_s=5.0)
