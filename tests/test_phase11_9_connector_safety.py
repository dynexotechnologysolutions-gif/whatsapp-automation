from __future__ import annotations

from pathlib import Path

import pytest

from app.config import (
	AppSettings,
	InvalidMessagingConfiguration,
	PROVIDER_MOCK,
	PROVIDER_WHATSAPP_WEB,
	load_settings,
)
from app.database.connection import get_session_factory, initialize_database
from app.messaging.base import DeliveryState, SendResult
from app.messaging.factory import create_connector
from app.messaging.mock_connector import MockConnector, SendRecord
from app.messaging.whatsapp_web_connector import WhatsAppWebConnector
from app.models import CampaignStatus, MessageStatus
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.contact_repository import ContactRepository
from app.repositories.message_repository import MessageRepository
from app.repositories.template_repository import TemplateRepository
from app.services.campaign_service import CampaignService
from app.services.csv_service import CSVService
from app.services.template_service import TemplateService
from app.ui.components.connector_status import is_simulation_mode
from app.worker.campaign_worker import CampaignWorker


def _url(tmp_path) -> str:
	return f"sqlite:///{(tmp_path / 'app.db').as_posix()}"


@pytest.fixture()
def db(tmp_path):
	url = _url(tmp_path)
	initialize_database(url)
	sf = get_session_factory(url)
	return sf, tmp_path


def _service(sf, connector=None) -> CampaignService:
	return CampaignService(
		campaign_repository=CampaignRepository(sf),
		contact_repository=ContactRepository(sf),
		template_repository=TemplateRepository(sf),
		message_repository=MessageRepository(sf),
		csv_service=CSVService(ContactRepository(sf)),
		template_service=TemplateService(TemplateRepository(sf)),
		connector=connector,
	)


def _build_queued(db, name: str, phones: list[str]):
	sf, tmp_path = db
	service = _service(sf)
	campaign = service.create_campaign(name)
	csv = tmp_path / f"{name}.csv"
	csv.write_text(
		"business_name,phone\n" + "\n".join(f"C{i},{p}" for i, p in enumerate(phones)),
		encoding="utf-8",
	)
	service.import_contacts(campaign.id, csv)
	template = service._template_service.create_template(f"T {name}", "hi {{business_name}}")
	service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)
	return campaign, service


def _make_worker(sf, connector, *, stop_event=None):
	return CampaignWorker(
		connector=connector,
		message_repository=MessageRepository(sf),
		campaign_repository=CampaignRepository(sf),
		stop_event=stop_event,
	)


# --- Deterministic real-connector test doubles (no browser ever starts) ----


class _DisconnectedWebConnector(WhatsAppWebConnector):
	"""A REAL WhatsAppWebConnector that is never connected (no executor/browser).

	Overrides the connection check and connect so every send fails safely with
	the connector's real "session not connected" result — the exact production
	path when WhatsApp Web is configured but no session exists yet.
	"""

	def __init__(self) -> None:
		super().__init__(
			transport_factory=lambda: None,
			session_dir=".",
			command_timeout_s=5.0,
		)

	def is_connected(self) -> bool:
		return False

	def connect(self) -> bool:
		return False


class _UnknownConnector(MockConnector):
	"""Deterministic connector whose sends always end up delivery-UNKNOWN."""

	def send_message(self, phone_number: str, message: str) -> SendResult:
		self.calls.append(
			SendRecord(
				phone_number=phone_number,
				message=message,
				success=False,
				message_id=None,
			)
		)
		return SendResult(
			success=False,
			error="no confirmation received",
			delivery_state=DeliveryState.UNKNOWN,
		)


# --- STEP 9 named safety tests ---------------------------------------------


def test_mock_provider_uses_mock_connector():
	settings = AppSettings(messaging_provider=PROVIDER_MOCK, whatsapp_enabled=False)
	connector = create_connector(settings)
	assert isinstance(connector, MockConnector)
	assert not isinstance(connector, WhatsAppWebConnector)


def test_mock_provider_is_labeled_simulation(monkeypatch, tmp_path):
	script = tmp_path / "app_settings_label.py"
	script.write_text(
		"from app.ui.settings import render_settings_page\n"
		"render_settings_page()\n",
		encoding="utf-8",
	)
	from streamlit.testing.v1 import AppTest

	monkeypatch.setenv("MESSAGING_PROVIDER", "mock")
	monkeypatch.setenv("WHATSAPP_ENABLED", "false")
	try:
		at = AppTest.from_file(str(script), default_timeout=10)
		at.run()
		assert not at.exception
		texts = [element.value for element in at.warning] + [
			element.value for element in at.caption
		]
		assert any("SIMULATION MODE" in text for text in texts)
	finally:
		from app.services.whatsapp_service import reset_whatsapp_service

		reset_whatsapp_service()


def test_mock_provider_does_not_claim_real_whatsapp_delivery():
	settings = AppSettings(messaging_provider=PROVIDER_MOCK, whatsapp_enabled=False)
	assert is_simulation_mode(settings) is True
	source = Path("app/ui/campaign_detail.py").read_text(encoding="utf-8")
	# Mock campaigns must be explicitly labelled simulated, never "Submitted to WhatsApp Web".
	assert "SIMULATED (no real WhatsApp delivery)" in source


def test_whatsapp_web_provider_never_falls_back_to_mock():
	settings = AppSettings(messaging_provider=PROVIDER_WHATSAPP_WEB, whatsapp_enabled=False)
	with pytest.raises(InvalidMessagingConfiguration):
		create_connector(settings)


def test_invalid_provider_fails_configuration(monkeypatch):
	monkeypatch.setenv("MESSAGING_PROVIDER", "banana")
	with pytest.raises(InvalidMessagingConfiguration):
		load_settings()
	settings = AppSettings(messaging_provider="banana")
	with pytest.raises(InvalidMessagingConfiguration):
		create_connector(settings)


def test_real_provider_requires_real_connector(monkeypatch, tmp_path):
	monkeypatch.setenv("DATABASE_URL", _url(tmp_path))
	monkeypatch.setenv("MESSAGING_PROVIDER", PROVIDER_WHATSAPP_WEB)
	monkeypatch.setenv("WHATSAPP_ENABLED", "true")
	monkeypatch.setenv("WHATSAPP_SESSION_DIR", str(tmp_path / "sessions"))
	service = None
	connector = None
	try:
		service = CampaignService()
		connector = service._worker._connector
		assert isinstance(connector, WhatsAppWebConnector)
		assert not isinstance(connector, MockConnector)
	finally:
		if connector is not None:
			connector.shutdown()
		from app.services.whatsapp_service import reset_whatsapp_service

		reset_whatsapp_service()


def test_real_campaign_requires_connection(db):
	sf, _ = db
	campaign, _ = _build_queued(db, "ReqConn", ["+919876543210"])
	service = _service(sf, connector=_DisconnectedWebConnector())
	result = service.start_campaign(campaign.id, wait=True)
	assert result is not None
	stats = service.get_campaign_stats(campaign.id)
	assert stats.sent == 0
	assert stats.failed == 1
	job = MessageRepository(sf).list_by_campaign(campaign.id)[0]
	assert job.status == MessageStatus.FAILED
	assert "not connected" in (job.error_message or "").lower()


def test_disconnected_real_connector_does_not_mark_sent(db):
	sf, _ = db
	campaign, _ = _build_queued(db, "Disc", ["+919876543210", "+919876543211"])
	connector = _DisconnectedWebConnector()
	worker = _make_worker(sf, connector)
	run = worker.process_pending_jobs(campaign.id)
	# Phase 12: an unreachable connection is a campaign-level stop. Nothing is
	# marked SENT; the first job is FAILED and the rest stay PENDING so the
	# campaign can resume after reconnecting.
	assert run.sent == 0
	assert run.failed == 1
	assert run.skipped == 1
	assert run.campaign_status == CampaignStatus.PAUSED
	jobs = MessageRepository(sf).list_by_campaign(campaign.id)
	assert jobs[0].status == MessageStatus.FAILED
	assert "not connected" in (jobs[0].error_message or "").lower()
	assert jobs[1].status == MessageStatus.PENDING


def test_unknown_delivery_is_not_retried(db):
	sf, _ = db
	campaign, _ = _build_queued(db, "Unknown", ["+919876543210"])
	connector = _UnknownConnector()
	worker = _make_worker(sf, connector)
	first = worker.process_pending_jobs(campaign.id)
	assert first.failed == 1
	assert first.sent == 0
	job = MessageRepository(sf).list_by_campaign(campaign.id)[0]
	assert job.status == MessageStatus.FAILED
	assert (job.error_message or "").startswith("AMBIGUOUS:")
	# A second pass must not retry: the campaign is COMPLETED and the
	# connector must never see the same job again (duplicate-send safety).
	second = worker.process_pending_jobs(campaign.id)
	assert second.processed == 0
	assert len(connector.calls) == 1


def test_explicit_connector_injection_still_works(db):
	sf, _ = db
	injected = MockConnector()
	service = _service(sf, connector=injected)
	assert service._worker._connector is injected