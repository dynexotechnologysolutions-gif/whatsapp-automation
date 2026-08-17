from __future__ import annotations

from pathlib import Path

import pytest

from app.database.connection import get_session_factory, initialize_database
from app.messaging.mock_connector import MockConnector
from app.models import CampaignStatus
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.contact_repository import ContactRepository
from app.repositories.message_repository import MessageRepository
from app.repositories.template_repository import TemplateRepository
from app.services.campaign_service import CampaignService
from app.services.csv_service import CSVService
from app.services.template_service import TemplateService
from app.worker.campaign_worker import CampaignWorker


def _database_url(tmp_path) -> str:
    return f"sqlite:///{(tmp_path / 'app.db').as_posix()}"


def _write_csv(tmp_path, name: str, content: str) -> Path:
    file_path = tmp_path / name
    file_path.write_text(content, encoding="utf-8")
    return file_path


@pytest.fixture()
def services(tmp_path):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)
    session_factory = get_session_factory(database_url)
    service = CampaignService(
        campaign_repository=CampaignRepository(session_factory),
        contact_repository=ContactRepository(session_factory),
        template_repository=TemplateRepository(session_factory),
        message_repository=MessageRepository(session_factory),
        csv_service=CSVService(ContactRepository(session_factory)),
        template_service=TemplateService(TemplateRepository(session_factory)),
    )
    return service, session_factory


def _build_queued_campaign(service, tmp_path, name: str, csv_content: str, template_content: str):
    campaign = service.create_campaign(name)
    service.import_contacts(campaign.id, _write_csv(tmp_path, f"{name}.csv", csv_content))
    template = service._template_service.create_template(f"Template {name}", template_content)
    service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)
    return campaign, template


def _make_worker(session_factory, connector):
    return CampaignWorker(
        connector=connector,
        message_repository=MessageRepository(session_factory),
        campaign_repository=CampaignRepository(session_factory),
    )


def test_sent_message_is_exact_rendered_snapshot(services, tmp_path):
    service, session_factory = services
    campaign, _ = _build_queued_campaign(
        service,
        tmp_path,
        "Snap",
        "business_name,phone,owner_name\nABC Fashion,9876543210,Ravi\n",
        "Hi {{owner_name}}, visit {{business_name}}!",
    )
    connector = MockConnector()

    run = _make_worker(session_factory, connector).process_pending_jobs(campaign.id)

    assert run.sent == 1
    assert len(connector.calls) == 1
    assert connector.calls[0].message == "Hi Ravi, visit ABC Fashion!"


def test_worker_uses_stored_snapshot_not_re_render(services, tmp_path):
    service, session_factory = services
    campaign, template = _build_queued_campaign(
        service,
        tmp_path,
        "Immutable",
        "business_name,phone\nABC Fashion,9876543210\n",
        "Hello {{business_name}}",
    )

    service._template_service.update_template(template.id, content="CHANGED {{business_name}}")

    connector = MockConnector()
    run = _make_worker(session_factory, connector).process_pending_jobs(campaign.id)

    assert run.sent == 1
    assert connector.calls[0].message == "Hello ABC Fashion"
    assert "CHANGED" not in connector.calls[0].message


def test_database_snapshot_matches_sent_payload(services, tmp_path):
    service, session_factory = services
    campaign, _ = _build_queued_campaign(
        service,
        tmp_path,
        "DbSnap",
        "business_name,phone\nABC,9876543210\n",
        "Hi {{business_name}}",
    )
    connector = MockConnector()

    _make_worker(session_factory, connector).process_pending_jobs(campaign.id)

    job = MessageRepository(session_factory).list_by_campaign(campaign.id)[0]
    assert job.message == connector.calls[0].message == "Hi ABC"


def test_each_contact_receives_personalized_message(services, tmp_path):
    service, session_factory = services
    campaign, _ = _build_queued_campaign(
        service,
        tmp_path,
        "Personalized",
        "business_name,phone\nAlpha Store,9876543210\nBeta Store,9876543211\n",
        "Hello {{business_name}}!",
    )
    connector = MockConnector()

    run = _make_worker(session_factory, connector).process_pending_jobs(campaign.id)

    assert run.sent == 2
    assert {call.message for call in connector.calls} == {"Hello Alpha Store!", "Hello Beta Store!"}


def test_connector_receives_job_phone_number(services, tmp_path):
    service, session_factory = services
    campaign, _ = _build_queued_campaign(
        service,
        tmp_path,
        "Phone",
        "business_name,phone\nABC,9876543210\n",
        "Hi {{business_name}}",
    )
    connector = MockConnector()

    run = _make_worker(session_factory, connector).process_pending_jobs(campaign.id)

    assert run.sent == 1
    assert connector.calls[0].phone_number == "+919876543210"
