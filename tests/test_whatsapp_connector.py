from __future__ import annotations

import pytest

from app.messaging.base import MessagingConnector, SendResult
from app.messaging.browser_executor import BrowserExecutor, BrowserSessionLost, ExecutorError, ExecutorShutdown
from app.messaging.connection_state import ConnectionState
from app.messaging.transport import TransportError
from app.messaging.whatsapp_web_connector import WhatsAppWebConnector
from tests.fakes import FakeBrowserTransport, FakeTransportFactory


def _connector(
	transport: FakeBrowserTransport,
	*,
	send_timeout_s: float = 45.0,
	command_timeout_s: float = 60.0,
) -> WhatsAppWebConnector:
	factory = FakeTransportFactory(transport)
	connector = WhatsAppWebConnector(
		factory,
		session_dir="./storage/sessions/whatsapp",
		send_timeout_s=send_timeout_s,
		command_timeout_s=command_timeout_s,
	)
	return connector


def test_implements_messaging_connector():
	assert issubclass(WhatsAppWebConnector, MessagingConnector)
	connector = WhatsAppWebConnector(transport_factory=lambda: FakeBrowserTransport(), session_dir="./tmp")
	assert isinstance(connector, MessagingConnector)
	connector.shutdown()


def test_connect_success_when_already_logged_in():
	transport = FakeBrowserTransport(logged_in=True)
	connector = _connector(transport)
	assert connector.connect() is True
	assert connector.state == ConnectionState.CONNECTED
	assert connector.is_connected() is True
	connector.shutdown()


def test_connect_returns_false_when_qr_required():
	transport = FakeBrowserTransport(logged_in=False, qr_bytes=b"QR")
	connector = _connector(transport)
	assert connector.connect() is False
	assert connector.state == ConnectionState.QR_REQUIRED
	assert connector.qr_bytes == b"QR"
	assert connector.is_connected() is False
	connector.shutdown()


def test_connect_launch_failure():
	transport = FakeBrowserTransport(fail_open=RuntimeError("no chromium"))
	connector = _connector(transport)
	assert connector.connect() is False
	assert connector.state == ConnectionState.ERROR
	assert connector.error is not None
	connector.shutdown()


def test_single_executor_created():
	transport = FakeBrowserTransport(logged_in=True)
	connector = _connector(transport)
	connector.connect()
	executor = connector.executor
	connector.send_message("+919876543210", "hi")
	assert connector.executor is executor
	connector.shutdown()


def test_send_message_success():
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	connector = _connector(transport)
	connector.connect()
	result = connector.send_message("+919876543210", "Hello there")
	assert result.success is True
	assert result.message_id is None
	# Exact digits + message delivered to the transport.
	sends = [cmd for cmd in transport.commands if cmd[0] == "type_message"]
	assert sends == [("type_message", "Hello there")]
	opens = [cmd for cmd in transport.commands if cmd[0] == "open_chat"]
	assert opens == [("open_chat", "919876543210")]
	connector.shutdown()


def test_send_message_lazy_connection():
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	connector = _connector(transport)
	assert connector.is_connected() is False
	result = connector.send_message("+919876543210", "lazy")
	assert result.success is True
	assert connector.is_connected() is True
	connector.shutdown()


def test_non_e164_phone_controlled_error():
	transport = FakeBrowserTransport(logged_in=True)
	connector = _connector(transport)
	for bad in ["919876543210", "09876543210", "+91 98765", "abc", ""]:
		result = connector.send_message(bad, "hi")
		assert isinstance(result, SendResult)
		assert result.success is False
		assert "Invalid phone: not E164" in result.error
	connector.shutdown()


def test_send_when_not_connected_and_connect_fails():
	transport = FakeBrowserTransport(fail_open=RuntimeError("boom"))
	connector = _connector(transport)
	result = connector.send_message("+919876543210", "hi")
	assert result.success is False
	assert "session not connected" in result.error
	connector.shutdown()


def test_send_failure_maps_to_sendresult():
	transport = FakeBrowserTransport(logged_in=True, chat_ready=True, send_verified=False)
	connector = _connector(transport)
	connector.connect()
	result = connector.send_message("+919876543210", "hi")
	assert result.success is False
	assert "simulated" in result.error.lower()
	connector.shutdown()


def test_browser_session_lost_during_send():
	transport = FakeBrowserTransport(logged_in=True, send_session_lost=True)
	connector = _connector(transport)
	connector.connect()
	result = connector.send_message("+919876543210", "hi")
	assert result.success is False
	assert "session lost" in result.error.lower()
	assert connector.state == ConnectionState.ERROR
	assert connector.is_connected() is False
	connector.shutdown()


def test_executor_shutdown_maps_to_safe_result():
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	connector = _connector(transport)
	connector.connect()
	connector.shutdown()
	result = connector.send_message("+919876543210", "hi")
	assert result.success is False
	assert result.error is not None


def test_disconnect_idempotent():
	transport = FakeBrowserTransport(logged_in=True)
	connector = _connector(transport)
	connector.connect()
	connector.disconnect()
	assert connector.state == ConnectionState.DISCONNECTED
	assert connector.is_connected() is False
	connector.disconnect()  # safe
	connector.disconnect()
	connector.shutdown()


def test_check_login_poll():
	transport = FakeBrowserTransport(logged_in=False, qr_bytes=b"QR", login_flips_after_connect=True)
	connector = _connector(transport)
	assert connector.connect() is False
	assert connector.state == ConnectionState.QR_REQUIRED
	logged_in, qr = connector.check_login()
	assert logged_in is True
	assert connector.state == ConnectionState.CONNECTED
	connector.shutdown()


def test_capture_qr_refresh():
	transport = FakeBrowserTransport(logged_in=False, qr_bytes=b"NEW")
	connector = _connector(transport)
	connector.connect()
	assert connector.qr_bytes == b"NEW"
	transport.qr_bytes = b"REFRESHED"
	assert connector.capture_qr() == b"REFRESHED"
	connector.shutdown()


def test_connector_uses_executor_only():
	# The connector never touches browser objects: FakeBrowserTransport has no
	# click/goto; the only path to it is through the executor command queue.
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	connector = _connector(transport)
	connector.connect()
	connector.send_message("+919876543210", "x")
	assert any(cmd[0] == "open" for cmd in transport.commands)
	connector.shutdown()
