from __future__ import annotations

from pathlib import Path

import pytest

from app.database.connection import get_session_factory, initialize_database
from app.models import CampaignStatus, MessageStatus
from app.models.campaign import Campaign
from app.models.contact import Contact
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.contact_repository import ContactRepository
from app.repositories.template_repository import TemplateRepository
from app.repositories.message_repository import MessageRepository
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
    campaign_repo = CampaignRepository(session_factory)
    contact_repo = ContactRepository(session_factory)
    template_repo = TemplateRepository(session_factory)
    message_repo = MessageRepository(session_factory)
    return CampaignService(
        campaign_repository=campaign_repo,
        contact_repository=contact_repo,
        template_repository=template_repo,
        message_repository=message_repo,
        csv_service=CSVService(contact_repo),
        template_service=TemplateService(template_repo),
    ), session_factory


def test_valid_campaign_creation_and_persistence(services):
    service, session_factory = services

    campaign = service.create_campaign("Chennai Fashion Stores - Website Outreach", category="Fashion", description="Website proposal")

    assert campaign.id is not None
    assert campaign.status == CampaignStatus.DRAFT

    reloaded = CampaignRepository(session_factory).get_by_id(campaign.id)
    assert reloaded is not None
    assert reloaded.name == "Chennai Fashion Stores - Website Outreach"


def test_empty_campaign_name_is_rejected(services):
    service, _ = services

    with pytest.raises(ValueError, match="Please enter a campaign name"):
        service.create_campaign("   ")


def test_duplicate_campaign_name_is_rejected(services):
    service, _ = services

    service.create_campaign("Duplicate Campaign")

    with pytest.raises(ValueError, match="Campaign name already exists"):
        service.create_campaign("Duplicate Campaign")


def test_csv_import_places_contacts_in_campaign(services, tmp_path):
    service, _ = services
    campaign = service.create_campaign("Campaign A")
    csv_file = _write_csv(tmp_path, "campaign_a.csv", "business_name,phone\nABC Fashion,9876543210\nXYZ Textiles,+919876543211\n")

    result = service.import_contacts(campaign.id, csv_file)

    assert result.valid_rows == 2
    assert service.get_campaign_contact_count(campaign.id) == 2
    assert all(contact.campaign_id == campaign.id for contact in service.get_campaign_contacts(campaign.id))


def test_template_selection_and_render_preview(services, tmp_path):
    service, _ = services
    campaign = service.create_campaign("Campaign B")
    csv_file = _write_csv(
        tmp_path,
        "campaign_b.csv",
        "business_name,phone,owner_name,city\nABC Fashion,9876543210,Ravi,Chennai\n",
    )
    service.import_contacts(campaign.id, csv_file)
    template = service.list_templates()
    if not template:
        template = [service._template_service.create_template("Website Outreach V1", "Hi {{owner_name}}, {{business_name}} in {{city}}.")]
    else:
        template = template

    selected_template = template[0]
    service.set_campaign_template(campaign.id, selected_template.id)
    previews = service.preview_messages(campaign.id, selected_template.id, sample_size=1)

    assert previews[0].success is True
    assert "ABC Fashion" in previews[0].message


def test_campaign_isolation_is_preserved(services, tmp_path):
    service, _ = services
    campaign_a = service.create_campaign("Campaign A")
    campaign_b = service.create_campaign("Campaign B")

    service.import_contacts(campaign_a.id, _write_csv(tmp_path, "a.csv", "business_name,phone\nA Store,9876543210\n"))
    service.import_contacts(campaign_b.id, _write_csv(tmp_path, "b.csv", "business_name,phone\nB Store,9876543211\n"))

    assert {contact.business_name for contact in service.get_campaign_contacts(campaign_a.id)} == {"A Store"}
    assert {contact.business_name for contact in service.get_campaign_contacts(campaign_b.id)} == {"B Store"}


def test_save_campaign_persists_template_selection(services, tmp_path):
    service, session_factory = services
    campaign = service.create_campaign("Campaign Save")
    csv_file = _write_csv(tmp_path, "save.csv", "business_name,phone\nABC Fashion,9876543210\n")
    service.import_contacts(campaign.id, csv_file)
    template = service._template_service.create_template("Template Save", "Hi {{business_name}}")

    service.update_campaign(campaign.id, template_id=template.id)

    reopened_service = CampaignService(
        campaign_repository=CampaignRepository(session_factory),
        contact_repository=ContactRepository(session_factory),
        template_repository=TemplateRepository(session_factory),
        message_repository=MessageRepository(session_factory),
        csv_service=CSVService(ContactRepository(session_factory)),
        template_service=TemplateService(TemplateRepository(session_factory)),
    )
    reloaded = reopened_service.get_campaign(campaign.id)

    assert reloaded is not None
    assert reloaded.template_id == template.id
    assert reopened_service.get_campaign_contact_count(campaign.id) == 1
    # Phase 4 save keeps the campaign as a DRAFT; message jobs belong to Phase 5.
    assert reloaded.status == CampaignStatus.DRAFT


def test_ready_status_generates_message_jobs(services, tmp_path):
    service, session_factory = services
    campaign = service.create_campaign("Campaign with Jobs")
    csv_content = "business_name,phone\nTest Business 1,9991112222\nTest Business 2,9993334444\n"
    csv_file = _write_csv(tmp_path, "contacts_for_jobs.csv", csv_content)
    service.import_contacts(campaign.id, csv_file)

    template = service._template_service.create_template("Test Template", "Hello {{business_name}}")

    message_repo = MessageRepository(session_factory)

    # Initially, no message jobs should exist
    assert message_repo.count_by_status(MessageStatus.PENDING, campaign.id) == 0

    # Update campaign to READY status, which should trigger job generation
    updated_campaign = service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)

    assert updated_campaign is not None
    assert updated_campaign.status == CampaignStatus.READY

    # Verify message jobs were created
    jobs = message_repo.list_by_campaign(campaign.id)
    assert len(jobs) == 2
    assert all(job.status == MessageStatus.PENDING for job in jobs)
    assert {job.message for job in jobs} == {"Hello Test Business 1", "Hello Test Business 2"}


def test_ready_status_does_not_duplicate_message_jobs(services, tmp_path):
    service, session_factory = services
    campaign = service.create_campaign("Campaign with Duplicates")
    csv_content = "business_name,phone\nTest Business 1,9991112222\n"
    csv_file = _write_csv(tmp_path, "contacts_no_dupes.csv", csv_content)
    service.import_contacts(campaign.id, csv_file)

    template = service._template_service.create_template("Duplicate Test Template", "Message to {{business_name}}")

    message_repo = MessageRepository(session_factory)

    # First time setting to READY, jobs should be created
    service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)
    assert message_repo.count_by_status(MessageStatus.PENDING, campaign.id) == 1

    # Second time setting to READY, no new jobs should be created for existing contacts
    service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)
    assert message_repo.count_by_status(MessageStatus.PENDING, campaign.id) == 1


def test_invalid_status_transition_is_rejected(services):
    service, _ = services
    campaign = service.create_campaign("Invalid Transition")

    with pytest.raises(ValueError, match="Invalid campaign status transition from DRAFT to RUNNING"):
        service.update_campaign(campaign.id, status=CampaignStatus.RUNNING)

    assert service.get_campaign(campaign.id).status == CampaignStatus.DRAFT
