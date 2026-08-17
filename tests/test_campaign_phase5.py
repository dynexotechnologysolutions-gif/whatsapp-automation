from __future__ import annotations

from pathlib import Path

import pytest

from app.core.campaign_manager import validate_transition
from app.database.connection import get_session_factory, initialize_database
from app.models import CampaignStatus, MessageStatus
from app.models.contact import Contact
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.contact_repository import ContactRepository
from app.repositories.message_repository import MessageRepository
from app.repositories.template_repository import TemplateRepository
from app.services.campaign_service import CampaignService
from app.services.csv_service import CSVService
from app.services.template_service import TemplateService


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


def _build_ready_campaign(service, tmp_path, name: str, csv_content: str, template_content: str):
    campaign = service.create_campaign(name)
    service.import_contacts(campaign.id, _write_csv(tmp_path, f"{name}.csv", csv_content))
    template = service._template_service.create_template(f"Template {name}", template_content)
    service.update_campaign(campaign.id, template_id=template.id)
    return campaign, template


def test_state_machine_allows_valid_transitions():
    validate_transition(CampaignStatus.READY, CampaignStatus.RUNNING)
    validate_transition(CampaignStatus.RUNNING, CampaignStatus.PAUSED)
    validate_transition(CampaignStatus.PAUSED, CampaignStatus.RUNNING)
    validate_transition(CampaignStatus.RUNNING, CampaignStatus.STOPPED)
    validate_transition(CampaignStatus.PAUSED, CampaignStatus.STOPPED)
    validate_transition(CampaignStatus.RUNNING, CampaignStatus.COMPLETED)
    validate_transition(CampaignStatus.STOPPED, CampaignStatus.READY)
    validate_transition(CampaignStatus.DRAFT, CampaignStatus.READY)
    validate_transition(CampaignStatus.READY, CampaignStatus.READY)


def test_state_machine_rejects_invalid_transitions():
    with pytest.raises(ValueError, match="Invalid campaign status transition from DRAFT to COMPLETED"):
        validate_transition(CampaignStatus.DRAFT, CampaignStatus.COMPLETED)
    with pytest.raises(ValueError, match="Invalid campaign status transition from COMPLETED to DRAFT"):
        validate_transition(CampaignStatus.COMPLETED, CampaignStatus.DRAFT)
    with pytest.raises(ValueError, match="Invalid campaign status transition from DRAFT to PAUSED"):
        validate_transition(CampaignStatus.DRAFT, CampaignStatus.PAUSED)
    with pytest.raises(ValueError, match="Invalid campaign status transition from READY to COMPLETED"):
        validate_transition(CampaignStatus.READY, CampaignStatus.COMPLETED)


def test_queue_requires_contacts(services, tmp_path):
    service, session_factory = services
    campaign = service.create_campaign("No Contacts")
    template = service._template_service.create_template("Tpl", "Hi {{business_name}}")
    service.update_campaign(campaign.id, template_id=template.id)

    with pytest.raises(ValueError, match="at least one contact"):
        service.update_campaign(campaign.id, status=CampaignStatus.READY)

    assert service.get_campaign(campaign.id).status == CampaignStatus.DRAFT
    assert MessageRepository(session_factory).count_by_campaign(campaign.id) == 0


def test_queue_requires_template(services, tmp_path):
    service, session_factory = services
    campaign = service.create_campaign("No Template")
    service.import_contacts(campaign.id, _write_csv(tmp_path, "nt.csv", "business_name,phone\nABC,9876543210\n"))

    with pytest.raises(ValueError, match="selected template"):
        service.update_campaign(campaign.id, status=CampaignStatus.READY)

    assert service.get_campaign(campaign.id).status == CampaignStatus.DRAFT
    assert MessageRepository(session_factory).count_by_campaign(campaign.id) == 0


def test_multiple_contacts_generate_one_job_each(services, tmp_path):
    service, session_factory = services
    campaign = service.create_campaign("Multiple Contacts")
    csv_content = "business_name,phone\nAlpha,9876543210\nBeta,9876543211\nGamma,9876543212\n"
    service.import_contacts(campaign.id, _write_csv(tmp_path, "multi.csv", csv_content))
    template = service._template_service.create_template("Multi", "Hello {{business_name}}!")

    service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)

    message_repo = MessageRepository(session_factory)
    jobs = message_repo.list_by_campaign(campaign.id)
    assert len(jobs) == 3
    assert {job.message for job in jobs} == {"Hello Alpha!", "Hello Beta!", "Hello Gamma!"}
    assert all(job.status == MessageStatus.PENDING for job in jobs)
    assert all(job.template_id == template.id for job in jobs)
    assert message_repo.count_by_status(MessageStatus.PENDING, campaign.id) == 3


def test_queue_snapshots_are_immutable(services, tmp_path):
    service, session_factory = services
    campaign, template = _build_ready_campaign(
        service, tmp_path, "Snap", "business_name,phone\nABC Fashion,9876543210\n", "Hi {{business_name}}"
    )

    service.update_campaign(campaign.id, status=CampaignStatus.READY)

    message_repo = MessageRepository(session_factory)
    original = {job.message for job in message_repo.list_by_campaign(campaign.id)}
    assert original == {"Hi ABC Fashion"}

    service._template_service.update_template(template.id, content="CHANGED {{business_name}}")

    reloaded = {job.message for job in message_repo.list_by_campaign(campaign.id)}
    assert reloaded == {"Hi ABC Fashion"}
    assert all("CHANGED" not in job.message for job in message_repo.list_by_campaign(campaign.id))


def test_queue_isolation_between_campaigns(services, tmp_path):
    service, session_factory = services
    campaign_a, _ = _build_ready_campaign(
        service, tmp_path, "IsoA", "business_name,phone\nA Store,9876543210\n", "Msg {{business_name}}"
    )
    campaign_b, _ = _build_ready_campaign(
        service, tmp_path, "IsoB", "business_name,phone\nB Store,9876543211\n", "Msg {{business_name}}"
    )

    service.update_campaign(campaign_a.id, status=CampaignStatus.READY)

    message_repo = MessageRepository(session_factory)
    jobs_a = message_repo.list_by_campaign(campaign_a.id)
    assert len(jobs_a) == 1
    assert jobs_a[0].contact.campaign_id == campaign_a.id
    assert message_repo.count_by_campaign(campaign_b.id) == 0

    service.update_campaign(campaign_b.id, status=CampaignStatus.READY)

    assert len(message_repo.list_by_campaign(campaign_b.id)) == 1
    assert message_repo.count_by_campaign(campaign_a.id) == 1
    assert {job.phone for job in message_repo.list_by_campaign(campaign_a.id)} == {"+919876543210"}
    assert {job.phone for job in message_repo.list_by_campaign(campaign_b.id)} == {"+919876543211"}


def test_queue_campaign_convenience_method(services, tmp_path):
    service, session_factory = services
    campaign, template = _build_ready_campaign(
        service, tmp_path, "Convenience", "business_name,phone\nShop,9876543210\n", "Hi {{business_name}}"
    )

    updated = service.queue_campaign(campaign.id)

    assert updated is not None
    assert updated.status == CampaignStatus.READY
    assert MessageRepository(session_factory).count_by_campaign(campaign.id) == 1


def test_missing_optional_variable_still_queues(services, tmp_path):
    service, session_factory = services
    campaign = service.create_campaign("Optional Missing")
    service.import_contacts(
        campaign.id, _write_csv(tmp_path, "opt.csv", "business_name,phone\nABC,9876543210\n")
    )
    template = service._template_service.create_template("Opt", "Hi {{business_name}}, contact {{owner_name}}.")

    service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)

    jobs = MessageRepository(session_factory).list_by_campaign(campaign.id)
    assert len(jobs) == 1
    assert jobs[0].message == "Hi ABC, contact ."


def test_queue_rejects_when_required_field_missing(services):
    service, session_factory = services
    campaign = service.create_campaign("Broken Contact")
    ContactRepository(session_factory).create(
        Contact(campaign_id=campaign.id, business_name="", phone="+919876543210")
    )
    template = service._template_service.create_template("Req", "Hi {{business_name}}")

    with pytest.raises(ValueError, match="could not be rendered"):
        service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)

    assert service.get_campaign(campaign.id).status == CampaignStatus.DRAFT
    assert MessageRepository(session_factory).count_by_campaign(campaign.id) == 0
