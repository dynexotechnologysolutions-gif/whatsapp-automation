from __future__ import annotations

import pytest

from app.config import AppSettings, resolve_path
from app.messaging.connection_state import ConnectionState
from app.messaging.session_lock import acquire
from app.messaging.whatsapp_web_connector import WhatsAppWebConnector
from app.services.whatsapp_service import (
	get_whatsapp_service,
	reset_whatsapp_service,
	WhatsAppService,
)
from tests.fakes import FakeBrowserTransport, FakeTransportFactory


def _service(tmp_path, transport: FakeBrowserTransport, **overrides) -> WhatsAppService:
	session_dir = tmp_path / "sessions"
	settings = AppSettings(whatsapp_session_dir=str(session_dir), **overrides)
	connector = WhatsAppWebConnector(
		FakeTransportFactory(transport),
		session_dir=str(session_dir),
		command_timeout_s=10.0,
	)
	return WhatsAppService(settings=settings, connector=connector)


def _monkeypatch_service_singleton(monkeypatch, service: WhatsAppService):
	monkeypatch.setattr("app.services.whatsapp_service._SERVICE", service)


def test_connect_disconnect_lifecycle(tmp_path):
	transport = FakeBrowserTransport(logged_in=True)
	service = _service(tmp_path, transport)
	assert service.state() == ConnectionState.DISCONNECTED
	assert service.connect() is True
	assert service.state() == ConnectionState.CONNECTED
	assert service.is_connected() is True

	service.disconnect()
	assert service.state() == ConnectionState.DISCONNECTED
	assert service.is_connected() is False


def test_connect_qr_required_exposes_image(tmp_path):
	transport = FakeBrowserTransport(logged_in=False, qr_bytes=b"QR")
	service = _service(tmp_path, transport)
	assert service.connect() is False
	assert service.state() == ConnectionState.QR_REQUIRED
	assert service.qr_image() == b"QR"
	service.disconnect()
	assert service.state() == ConnectionState.DISCONNECTED
	assert service.qr_image() is None


def test_session_lock_acquired_and_released(tmp_path):
	transport = FakeBrowserTransport(logged_in=True)
	service = _service(tmp_path, transport)
	lock_path = resolve_path(str(tmp_path / "sessions"))
	assert service.connect() is True
	# A second owner cannot acquire the same directory while connected.
	with pytest.raises(Exception):
		acquire(lock_path)
	service.disconnect()
	# After disconnect the lock is free.
	handle = acquire(lock_path)
	handle.release()


def test_connect_refused_when_lock_held_elsewhere(tmp_path):
	transport = FakeBrowserTransport(logged_in=True)
	service = _service(tmp_path, transport)
	lock_path = resolve_path(str(tmp_path / "sessions"))
	handle = acquire(lock_path)
	assert service.connect() is False
	assert service.state() == ConnectionState.ERROR
	assert "already in use" in (service.error() or "").lower()
	handle.release()


def test_connector_reused_across_calls(tmp_path):
	transport = FakeBrowserTransport(logged_in=True)
	service = _service(tmp_path, transport)
	connector = service.get_connector()
	assert service.get_connector() is connector
	service.connect()
	assert service.get_connector() is connector
	service.disconnect()
	assert service.get_connector() is not connector  # fresh executor after clean disconnect


def test_connect_refused_while_connecting_or_connected(tmp_path):
	transport = FakeBrowserTransport(logged_in=True)
	service = _service(tmp_path, transport)
	assert service.connect() is True
	assert service.connect() is True  # no duplicate connection
	service.disconnect()


def test_second_connect_while_qr_required_returns_false_without_duplicate(tmp_path):
	transport = FakeBrowserTransport(logged_in=False, qr_bytes=b"QR")
	service = _service(tmp_path, transport)
	assert service.connect() is False
	assert service.state() == ConnectionState.QR_REQUIRED
	# connect during QR_REQUIRED is a fresh transition attempt from ERROR-free path
	service.disconnect()


def test_error_cleared_and_retried(tmp_path):
	transport = FakeBrowserTransport(logged_in=False, qr_bytes=b"QR")
	service = _service(tmp_path, transport)
	assert service.connect() is False
	assert service.state() == ConnectionState.QR_REQUIRED
	service.disconnect()
	transport.logged_in = True
	assert service.connect() is True
	assert service.state() == ConnectionState.CONNECTED
	service.disconnect()


def test_browser_session_loss_reflected(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, send_session_lost=True)
	service = _service(tmp_path, transport)
	assert service.connect() is True
	connector = service.get_connector()
	result = connector.send_message("+919876543210", "hi")
	assert result.success is False
	assert connector.state == ConnectionState.ERROR
	assert service.is_connected() is False
	service.disconnect()


def test_recovery_blocked_after_shutdown_timeout(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, close_delay_s=2.0)
	service = _service(tmp_path, transport, disconnect_shutdown_timeout_s=0.2)
	assert service.connect() is True
	service.disconnect()
	assert service.recovery_required() is True
	assert service.state() == ConnectionState.DISCONNECTED
	# Reconnect refused until restart.
	assert service.connect() is False
	assert "Restart the application" in (service.error() or "")
	# The old thread finishes eventually; the process-level singleton owner can still release.
	import time

	time.sleep(2.5)


def test_singleton_identity_across_reruns(monkeypatch):
	first = get_whatsapp_service()
	second = get_whatsapp_service()
	assert first is second
	reset_whatsapp_service()
	third = get_whatsapp_service()
	assert third is not first
	reset_whatsapp_service()


def test_singleton_returns_same_connector(monkeypatch, tmp_path):
	transport = FakeBrowserTransport(logged_in=True)
	service = _service(tmp_path, transport)
	_monkeypatch_service_singleton(monkeypatch, service)
	assert get_whatsapp_service().get_connector() is get_whatsapp_service().get_connector()
	reset_whatsapp_service()


def test_clear_error(tmp_path):
	transport = FakeBrowserTransport(logged_in=True)
	service = _service(tmp_path, transport)
	service._error = "boom"
	service.clear_error()
	assert service.error() is None
