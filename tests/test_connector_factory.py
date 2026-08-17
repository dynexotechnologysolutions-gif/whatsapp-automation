from __future__ import annotations

import pytest

from app.config import AppSettings, InvalidMessagingConfiguration
from app.messaging.factory import create_connector
from app.messaging.mock_connector import MockConnector
from app.messaging.whatsapp_web_connector import WhatsAppWebConnector


def test_mock_provider_default():
	assert isinstance(create_connector(), MockConnector)


def test_mock_provider_explicit():
	settings = AppSettings(messaging_provider="mock", whatsapp_enabled=False)
	assert isinstance(create_connector(settings), MockConnector)


def test_whatsapp_provider_disabled_fails_configuration():
	# Phase 11.9: whatsapp_web without WHATSAPP_ENABLED=true must fail loudly,
	# never silently fall back to a mock that pretends to send.
	settings = AppSettings(messaging_provider="whatsapp_web", whatsapp_enabled=False)
	with pytest.raises(InvalidMessagingConfiguration):
		create_connector(settings)


def test_whatsapp_provider_requires_enabled_flag(monkeypatch, tmp_path):
	settings = AppSettings(
		messaging_provider="whatsapp_web",
		whatsapp_enabled=True,
		whatsapp_session_dir=str(tmp_path / "sessions"),
	)
	connector = create_connector(settings)
	assert isinstance(connector, WhatsAppWebConnector)
	# Clean teardown so the singleton never holds a browser/lock.
	connector.shutdown()
