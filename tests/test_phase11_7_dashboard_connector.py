from __future__ import annotations

from pathlib import Path

import pytest

from app.config import load_settings
from app.messaging.factory import create_connector
from app.messaging.mock_connector import MockConnector
from app.messaging.whatsapp_web_connector import WhatsAppWebConnector
from app.services.campaign_service import CampaignService
from app.services.whatsapp_service import get_whatsapp_service, reset_whatsapp_service
from app.ui import dashboard


def _url(tmp_path) -> str:
	return f"sqlite:///{(tmp_path / 'app.db').as_posix()}"


@pytest.fixture(autouse=True)
def _whatsapp_singleton_isolation():
	"""Ensure tests that flip MESSAGING_PROVIDER don't leak the global singleton."""
	reset_whatsapp_service()
	yield
	reset_whatsapp_service()


# ---------------------------------------------------------------------------
# A. Dashboard does not hard-code MockConnector (static source audit)
# ---------------------------------------------------------------------------

def test_dashboard_does_not_hardcode_mock_connector():
	source = Path("app/ui/dashboard.py").read_text(encoding="utf-8")
	# No bare CampaignService() that would fall back to MockConnector.
	assert "CampaignService()" not in source
	# The connector must be selected through the application's factory/provider path.
	assert "create_connector" in source
	assert "load_settings" in source


# ---------------------------------------------------------------------------
# B. Dashboard resolves the connector through the factory (configurable)
# ---------------------------------------------------------------------------

def test_dashboard_service_uses_factory_not_hardcoded_mock(monkeypatch, tmp_path):
	# The dashboard must OBTAIN the connector from create_connector (the app's
	# configured selector), not instantiate MockConnector itself. A sentinel
	# proves the wiring goes through the factory path.
	sentinel = object()
	monkeypatch.setattr(dashboard, "create_connector", lambda settings: sentinel)
	monkeypatch.setenv("DATABASE_URL", _url(tmp_path))

	service = dashboard._get_service()

	assert service._worker._connector is sentinel


# ---------------------------------------------------------------------------
# C. In whatsapp_web mode the dashboard uses the singleton connector (no duplicate)
# ---------------------------------------------------------------------------

def test_dashboard_in_whatsapp_web_mode_uses_singleton_connector(monkeypatch, tmp_path):
	monkeypatch.setenv("MESSAGING_PROVIDER", "whatsapp_web")
	monkeypatch.setenv("WHATSAPP_ENABLED", "true")
	monkeypatch.setenv("WHATSAPP_HEADLESS", "true")
	monkeypatch.setenv("WHATSAPP_SESSION_DIR", str(tmp_path / "sessions"))
	monkeypatch.setenv("DATABASE_URL", _url(tmp_path))

	svc1 = dashboard._get_service()
	svc2 = dashboard._get_service()

	conn1 = svc1._worker._connector
	conn2 = svc2._worker._connector

	# Same singleton connector reused — no duplicate connector/browser/session.
	assert conn1 is conn2
	# Shared with the WhatsAppService singleton (single owner model).
	assert conn1 is get_whatsapp_service().get_connector()
	# Production mode must NOT silently fall back to the mock.
	assert not isinstance(conn1, MockConnector)
	assert isinstance(conn1, WhatsAppWebConnector)


# ---------------------------------------------------------------------------
# D. Test doubles can still be injected explicitly (DI preserved)
# ---------------------------------------------------------------------------

def test_explicit_connector_injection_still_supported(monkeypatch, tmp_path):
	monkeypatch.setenv("DATABASE_URL", _url(tmp_path))
	injected = MockConnector()

	service = CampaignService(connector=injected)

	assert service._worker._connector is injected


# ---------------------------------------------------------------------------
# E. UI safety: dashboard data path renders while WhatsApp is disconnected
# ---------------------------------------------------------------------------

def test_dashboard_renders_when_whatsapp_disconnected(monkeypatch, tmp_path):
	monkeypatch.setenv("MESSAGING_PROVIDER", "whatsapp_web")
	monkeypatch.setenv("WHATSAPP_ENABLED", "true")
	monkeypatch.setenv("WHATSAPP_SESSION_DIR", str(tmp_path / "sessions"))
	monkeypatch.setenv("DATABASE_URL", _url(tmp_path))

	from app.database.connection import initialize_database

	initialize_database(_url(tmp_path))

	# _get_service builds a real (un-started) connector whose state is DISCONNECTED;
	# rendering dashboard metrics must not require a connected session.
	service = dashboard._get_service()
	assert get_whatsapp_service().state is not None
	metrics = service.get_dashboard_metrics()
	assert metrics.campaign_total == 0
	assert service.get_campaign_summaries() == []
	# Repeated reads remain safe.
	service.get_dashboard_metrics()


# ---------------------------------------------------------------------------
# F. Mock mode still produces a MockConnector through the factory (configurable dev)
# ---------------------------------------------------------------------------

def test_mock_mode_still_provides_mock_connector(monkeypatch, tmp_path):
	monkeypatch.setenv("MESSAGING_PROVIDER", "mock")
	monkeypatch.setenv("WHATSAPP_ENABLED", "false")
	monkeypatch.setenv("DATABASE_URL", _url(tmp_path))
	monkeypatch.setenv("WHATSAPP_SESSION_DIR", str(tmp_path / "sessions"))

	# Mock connector is selected by configuration (the factory), not by a hard-coded
	# UI reference — proving the dashboard no longer special-cases the mock.
	conn = create_connector(load_settings())
	assert isinstance(conn, MockConnector)
