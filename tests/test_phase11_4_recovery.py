import pytest
from app.models import CampaignStatus, MessageStatus
from app.models.campaign import Campaign
from app.models.contact import Contact
from app.models.message_job import MessageJob
from app.models.template import Template
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.contact_repository import ContactRepository
from app.repositories.message_repository import MessageRepository
from app.repositories.template_repository import TemplateRepository
from app.services.campaign_service import CampaignService
from app.services.csv_service import CSVService
from app.services.template_service import TemplateService

@pytest.fixture
def service(tmp_path):
    from app.database.connection import get_session_factory, initialize_database
    url = f"sqlite:///{(tmp_path / 'app.db').as_posix()}"
    initialize_database(url)
    sf = get_session_factory(url)
    return CampaignService(
        campaign_repository=CampaignRepository(sf),
        contact_repository=ContactRepository(sf),
        template_repository=TemplateRepository(sf),
        message_repository=MessageRepository(sf),
        csv_service=CSVService(ContactRepository(sf)),
        template_service=TemplateService(
            TemplateRepository(sf),
            message_repository=MessageRepository(sf),
            campaign_repository=CampaignRepository(sf),
        ),
    ), sf

def _seed_job(sf, name, campaign_status, job_status, error_message=None):
    template = TemplateRepository(sf).create(Template(name=f"{name} template", content="Hi"))
    campaign = CampaignRepository(sf).create(
        Campaign(name=name, status=campaign_status, template_id=template.id)
    )
    contact = ContactRepository(sf).create(
        Contact(campaign_id=campaign.id, business_name=name, phone="+1")
    )
    job = MessageRepository(sf).create(
        MessageJob(
            campaign_id=campaign.id,
            contact_id=contact.id,
            template_id=template.id,
            phone=contact.phone,
            message="hi",
            status=job_status,
            error_message=error_message,
        )
    )
    return campaign, job

def test_no_stale_campaigns(service):
    s, sf = service
    s.recover_stale_campaigns()
    # No exception -> success

def test_running_campaign_recovery(service):
    s, sf = service
    campaign, job = _seed_job(sf, "Running", CampaignStatus.RUNNING, MessageStatus.SENDING)

    s.recover_stale_campaigns()

    # Assert Campaign PAUSED
    refreshed = CampaignRepository(sf).get_by_id(campaign.id)
    assert refreshed.status == CampaignStatus.PAUSED

    # Assert Job PENDING
    refreshed_job = MessageRepository(sf).get_by_id(job.id)
    assert refreshed_job.status == MessageStatus.PENDING

def test_terminal_state_preservation(service):
    s, sf = service
    campaign, job = _seed_job(sf, "Terminal", CampaignStatus.COMPLETED, MessageStatus.SENT)

    s.recover_stale_campaigns()

    # Assert terminal state unchanged
    refreshed = CampaignRepository(sf).get_by_id(campaign.id)
    assert refreshed.status == CampaignStatus.COMPLETED
    refreshed_job = MessageRepository(sf).get_by_id(job.id)
    assert refreshed_job.status == MessageStatus.SENT

def test_unknown_safety(service):
    s, sf = service
    campaign, job = _seed_job(
        sf,
        "Unknown",
        CampaignStatus.RUNNING,
        MessageStatus.FAILED,
        error_message="AMBIGUOUS: Some unknown error",
    )

    s.recover_stale_campaigns()

    # Assert UNKNOWN job remains FAILED/non-retryable
    refreshed_job = MessageRepository(sf).get_by_id(job.id)
    assert refreshed_job.status == MessageStatus.FAILED
    assert "AMBIGUOUS" in refreshed_job.error_message

def test_idempotency(service):
    s, sf = service
    campaign, job = _seed_job(sf, "Idem", CampaignStatus.RUNNING, MessageStatus.SENDING)

    s.recover_stale_campaigns()
    s.recover_stale_campaigns() # Second call

    # Still PAUSED/PENDING
    assert CampaignRepository(sf).get_by_id(campaign.id).status == CampaignStatus.PAUSED
    assert MessageRepository(sf).get_by_id(job.id).status == MessageStatus.PENDING

def test_multiple_campaigns(service):
    s, sf = service
    for i in range(2):
        _seed_job(sf, f"C{i}", CampaignStatus.RUNNING, MessageStatus.SENDING)

    s.recover_stale_campaigns()

    for i in range(2):
        assert CampaignRepository(sf).get_by_name(f"C{i}").status == CampaignStatus.PAUSED
