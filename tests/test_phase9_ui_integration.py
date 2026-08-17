from __future__ import annotations

import base64
from pathlib import Path

from app.config import AppSettings
from app.messaging.connection_state import ConnectionState
from app.messaging.whatsapp_web_connector import WhatsAppWebConnector
from app.services.whatsapp_service import WhatsAppService, reset_whatsapp_service
from tests.fakes import FakeBrowserTransport, FakeTransportFactory

# 1x1 transparent PNG used as a stand-in QR image for the UI smoke test.
_PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


def test_navigation_page_names():
	from app.ui.navigation import PAGE_NAMES, render_navigation

	assert PAGE_NAMES == ["Dashboard", "Campaigns", "Templates", "Settings"]
	assert callable(render_navigation)


def test_all_ui_pages_import_cleanly():
	import app.ui.campaign_create  # noqa: F401
	import app.ui.campaign_detail  # noqa: F401
	import app.ui.campaigns  # noqa: F401
	import app.ui.dashboard  # noqa: F401
	import app.ui.navigation  # noqa: F401
	import app.ui.settings  # noqa: F401
	import app.ui.templates  # noqa: F401
	import app.ui.components.progress  # noqa: F401
	import app.ui.components.status_badge  # noqa: F401


def test_settings_state_labels_cover_every_state():
	from app.ui.settings import _STATE_LABELS

	assert set(_STATE_LABELS) == set(ConnectionState)


def test_settings_panel_uses_service_singleton_not_browser_machinery():
	settings_source = Path("app/ui/settings.py").read_text(encoding="utf-8")
	assert "from app.services.whatsapp_service import get_whatsapp_service" in settings_source
	for forbidden in ("WhatsAppWebConnector", "BrowserExecutor", "PlaywrightTransport", "import playwright"):
		assert forbidden not in settings_source


def test_whatsapp_state_retrievable_at_ui_boundary(tmp_path):
	session_dir = tmp_path / "sessions"
	settings = AppSettings(whatsapp_session_dir=str(session_dir))
	transport = FakeBrowserTransport(logged_in=False, qr_bytes=b"QR")
	connector = WhatsAppWebConnector(
		FakeTransportFactory(transport),
		session_dir=str(session_dir),
		command_timeout_s=10.0,
	)
	service = WhatsAppService(settings=settings, connector=connector)
	try:
		assert service.connect() is False
		# These are exactly the calls the Settings panel makes to render its QR panel.
		assert service.state() == ConnectionState.QR_REQUIRED
		assert service.qr_image() == b"QR"
	finally:
		service.disconnect()


def test_settings_mock_mode_smoke(monkeypatch, tmp_path):
	script = tmp_path / "app_settings.py"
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
		assert at.title[0].value == "Settings"
		captions = [element.value for element in at.caption]
		assert any("Mock connector active" in text for text in captions)
	finally:
		reset_whatsapp_service()


def test_settings_qr_mode_smoke(monkeypatch, tmp_path):
	session_dir = tmp_path / "sessions"
	settings = AppSettings(whatsapp_session_dir=str(session_dir))
	transport = FakeBrowserTransport(logged_in=False, qr_bytes=_PNG)
	connector = WhatsAppWebConnector(
		FakeTransportFactory(transport),
		session_dir=str(session_dir),
		command_timeout_s=10.0,
	)
	service = WhatsAppService(settings=settings, connector=connector)
	assert service.connect() is False
	assert service.state() == ConnectionState.QR_REQUIRED

	from streamlit.testing.v1 import AppTest

	monkeypatch.setattr("app.services.whatsapp_service._SERVICE", service)
	monkeypatch.setenv("MESSAGING_PROVIDER", "whatsapp_web")
	monkeypatch.setenv("WHATSAPP_ENABLED", "true")
	try:
		def _qr_smoke() -> None:
			from app.ui.settings import render_settings_page

			render_settings_page()

		# from_function runs in-process, so the monkeypatched singleton and
		# env are visible (from_file spawns a subprocess in Streamlit >= 1.46).
		at = AppTest.from_function(_qr_smoke, default_timeout=10)
		at.run()
		assert not at.exception
		images = at.get("imgs")
		assert len(images) >= 1  # QR data displayed when available
	finally:
		service.disconnect()
		reset_whatsapp_service()


_CAMPAIGN_DETAIL_SCRIPT = (
	"import os\n"
	"from app.database.connection import get_session_factory, initialize_database\n"
	"from app.models import CampaignStatus\n"
	"from app.repositories.campaign_repository import CampaignRepository\n"
	"from app.repositories.contact_repository import ContactRepository\n"
	"from app.repositories.message_repository import MessageRepository\n"
	"from app.repositories.template_repository import TemplateRepository\n"
	"from app.services.campaign_service import CampaignService\n"
	"from app.services.csv_service import CSVService\n"
	"from app.services.template_service import TemplateService\n"
	"from app.ui.campaign_detail import render_campaign_detail\n"
	"url = os.environ['P9_DB_URL']\n"
	"initialize_database(url)\n"
	"sf = get_session_factory(url)\n"
	"service = CampaignService(\n"
	"    campaign_repository=CampaignRepository(sf),\n"
	"    contact_repository=ContactRepository(sf),\n"
	"    template_repository=TemplateRepository(sf),\n"
	"    message_repository=MessageRepository(sf),\n"
	"    csv_service=CSVService(ContactRepository(sf)),\n"
	"    template_service=TemplateService(TemplateRepository(sf),\n"
	"        message_repository=MessageRepository(sf),\n"
	"        campaign_repository=CampaignRepository(sf)),\n"
	")\n"
	"campaign = service.get_campaign_by_name('UI E2E')\n"
	"if campaign is None:\n"
	"    campaign = service.create_campaign('UI E2E')\n"
	"    with open(os.environ['P9_CSV'], encoding='utf-8') as handle:\n"
	"        service.import_contacts(campaign.id, handle)\n"
	"    service._template_service.create_template('UI Template', 'Hi {{business_name}}')\n"
	"status = os.environ['P9_STATUS']\n"
	"if status == 'READY':\n"
	"    template = service.list_templates()[0]\n"
	"    service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)\n"
	"elif status == 'RUNNING':\n"
	"    service.update_campaign(campaign.id, status=CampaignStatus.RUNNING)\n"
	"elif status == 'PAUSED':\n"
	"    service.update_campaign(campaign.id, status=CampaignStatus.PAUSED)\n"
	"render_campaign_detail(service, campaign.id)\n"
)


def _campaign_detail_apptest(monkeypatch, tmp_path, status: str):
	script = tmp_path / "app_campaign_detail.py"
	script.write_text(_CAMPAIGN_DETAIL_SCRIPT, encoding="utf-8")
	csv_path = tmp_path / "contacts.csv"
	csv_path.write_text("business_name,phone\nAcme,9876543210\n", encoding="utf-8")
	monkeypatch.setenv("P9_DB_URL", f"sqlite:///{(tmp_path / 'app.db').as_posix()}")
	monkeypatch.setenv("P9_CSV", str(csv_path))
	monkeypatch.setenv("P9_STATUS", status)
	monkeypatch.setenv("MESSAGING_PROVIDER", "mock")
	monkeypatch.setenv("WHATSAPP_ENABLED", "false")

	from streamlit.testing.v1 import AppTest

	at = AppTest.from_file(str(script), default_timeout=10)
	at.run()
	assert not at.exception
	return at


def test_campaign_detail_ui_start_pause_resume_controls(monkeypatch, tmp_path):
	at_ready = _campaign_detail_apptest(monkeypatch, tmp_path, "READY")
	assert any(button.label == "Start campaign" for button in at_ready.button)

	at_running = _campaign_detail_apptest(monkeypatch, tmp_path, "RUNNING")
	labels_running = [button.label for button in at_running.button]
	assert "Pause" in labels_running
	assert "Stop" in labels_running

	at_paused = _campaign_detail_apptest(monkeypatch, tmp_path, "PAUSED")
	labels_paused = [button.label for button in at_paused.button]
	assert "Resume" in labels_paused
	assert "Stop" in labels_paused
