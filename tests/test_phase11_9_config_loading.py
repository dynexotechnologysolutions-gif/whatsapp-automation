from __future__ import annotations

import pytest

import app.config as config_module
from app.config import (
	PROVIDER_MOCK,
	PROVIDER_WHATSAPP_WEB,
	InvalidMessagingConfiguration,
	load_settings,
)
from app.messaging.factory import create_connector
from app.messaging.mock_connector import MockConnector
from app.messaging.whatsapp_web_connector import WhatsAppWebConnector
from app.ui.components.connector_status import is_simulation_mode

_ENV_KEYS = ("MESSAGING_PROVIDER", "WHATSAPP_ENABLED", "WHATSAPP_HEADLESS")


@pytest.fixture()
def env_file(tmp_path, monkeypatch):
	"""Point the .env loader at tmp_path/.env and clear the provider env vars."""
	monkeypatch.setattr(config_module, "_DOTENV_PATH", tmp_path / ".env")
	monkeypatch.setattr(config_module, "_DOTENV_VALUES", {})
	monkeypatch.setattr(config_module, "_dotenv_loaded", False)
	for key in _ENV_KEYS:
		monkeypatch.delenv(key, raising=False)
	return tmp_path


def test_env_whatsapp_web_loads_correctly(env_file):
	(env_file / ".env").write_text(
		"MESSAGING_PROVIDER=whatsapp_web\nWHATSAPP_ENABLED=true\n", encoding="utf-8"
	)
	assert load_settings().messaging_provider == PROVIDER_WHATSAPP_WEB


def test_env_whatsapp_enabled_true_parses_true(env_file):
	(env_file / ".env").write_text(
		"MESSAGING_PROVIDER=whatsapp_web\nWHATSAPP_ENABLED=true\n", encoding="utf-8"
	)
	assert load_settings().whatsapp_enabled is True


def test_env_whatsapp_headless_false_parses_false(env_file):
	(env_file / ".env").write_text("WHATSAPP_HEADLESS=false\n", encoding="utf-8")
	assert load_settings().whatsapp_headless is False


def test_process_environment_overrides_env_file(env_file, monkeypatch):
	(env_file / ".env").write_text(
		"MESSAGING_PROVIDER=mock\nWHATSAPP_ENABLED=false\n", encoding="utf-8"
	)
	monkeypatch.setenv("MESSAGING_PROVIDER", PROVIDER_WHATSAPP_WEB)
	monkeypatch.setenv("WHATSAPP_ENABLED", "true")
	settings = load_settings()
	assert settings.messaging_provider == PROVIDER_WHATSAPP_WEB
	assert settings.whatsapp_enabled is True


def test_missing_env_has_safe_defaults(monkeypatch):
	for key in _ENV_KEYS:
		monkeypatch.delenv(key, raising=False)
	settings = load_settings()
	assert settings.messaging_provider == PROVIDER_MOCK
	assert settings.whatsapp_enabled is False
	assert settings.whatsapp_headless is False


def test_whatsapp_web_without_enabled_raises(env_file):
	(env_file / ".env").write_text(
		"MESSAGING_PROVIDER=whatsapp_web\nWHATSAPP_ENABLED=false\n", encoding="utf-8"
	)
	with pytest.raises(InvalidMessagingConfiguration):
		load_settings()


def test_mock_mode_remains_simulation(env_file):
	(env_file / ".env").write_text(
		"MESSAGING_PROVIDER=mock\nWHATSAPP_ENABLED=false\n", encoding="utf-8"
	)
	settings = load_settings()
	assert is_simulation_mode(settings) is True
	assert isinstance(create_connector(settings), MockConnector)


def test_unknown_provider_raises(env_file):
	(env_file / ".env").write_text("MESSAGING_PROVIDER=banana\n", encoding="utf-8")
	with pytest.raises(InvalidMessagingConfiguration):
		load_settings()


def test_whatsapp_web_resolves_to_real_connector(env_file):
	(env_file / ".env").write_text(
		"MESSAGING_PROVIDER=whatsapp_web\nWHATSAPP_ENABLED=true\n", encoding="utf-8"
	)
	connector = None
	try:
		connector = create_connector(load_settings())
		assert isinstance(connector, WhatsAppWebConnector)
	finally:
		if connector is not None:
			connector.shutdown()
		from app.services.whatsapp_service import reset_whatsapp_service

		reset_whatsapp_service()


def test_whatsapp_web_never_resolves_to_mock(env_file):
	(env_file / ".env").write_text(
		"MESSAGING_PROVIDER=whatsapp_web\nWHATSAPP_ENABLED=false\n", encoding="utf-8"
	)
	with pytest.raises(InvalidMessagingConfiguration):
		load_settings()