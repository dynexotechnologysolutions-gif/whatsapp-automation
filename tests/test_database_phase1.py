from __future__ import annotations

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from app.database.connection import get_engine, get_session_factory, initialize_database
from app.models import CampaignStatus, MessageStatus
from app.models.campaign import Campaign
from app.models.contact import Contact
from app.models.message_job import MessageJob
from app.models.template import Template
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.contact_repository import ContactRepository
from app.repositories.message_repository import MessageRepository
from app.repositories.template_repository import TemplateRepository


def _database_url(tmp_path) -> str:
    return f"sqlite:///{(tmp_path / 'app.db').as_posix()}"


@pytest.fixture()
def session_factory(tmp_path):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)
    return get_session_factory(database_url)


def test_database_initialization_creates_tables(tmp_path):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)

    engine = get_engine(database_url)
    table_names = set(inspect(engine).get_table_names())

    assert table_names == {"campaigns", "contacts", "templates", "message_jobs"}


def test_campaign_repository_crud(session_factory):
    repository = CampaignRepository(session_factory)

    created = repository.create(
        Campaign(
            name="Fashion Stores Chennai",
            category="Fashion",
            description="Outreach campaign",
            status=CampaignStatus.DRAFT,
        )
    )

    assert created.id is not None

    fetched = repository.get_by_id(created.id)
    assert fetched is not None
    assert fetched.name == "Fashion Stores Chennai"

    updated = repository.update(created.id, status=CampaignStatus.READY, category="Retail")
    assert updated is not None
    assert updated.status == CampaignStatus.READY
    assert updated.category == "Retail"

    assert repository.delete(created.id) is True
    assert repository.get_by_id(created.id) is None


def test_contact_repository_campaign_isolation(session_factory):
    campaign_repository = CampaignRepository(session_factory)
    contact_repository = ContactRepository(session_factory)

    campaign_a = campaign_repository.create(Campaign(name="Campaign A", status=CampaignStatus.DRAFT))
    campaign_b = campaign_repository.create(Campaign(name="Campaign B", status=CampaignStatus.DRAFT))

    contact_repository.create_many(
        [
            Contact(campaign_id=campaign_a.id, business_name="A1", phone="+1111111111"),
            Contact(campaign_id=campaign_a.id, business_name="A2", phone="+1111111112"),
            Contact(campaign_id=campaign_b.id, business_name="B1", phone="+2222222222"),
        ]
    )

    assert contact_repository.count_by_campaign(campaign_a.id) == 2
    assert contact_repository.count_by_campaign(campaign_b.id) == 1
    assert [contact.business_name for contact in contact_repository.list_by_campaign(campaign_a.id)] == ["A1", "A2"]
    assert [contact.business_name for contact in contact_repository.list_by_campaign(campaign_b.id)] == ["B1"]


def test_template_repository_create_and_retrieve(session_factory):
    repository = TemplateRepository(session_factory)

    created = repository.create(
        Template(
            name="Website Outreach V1",
            description="Default outreach template",
            content="Hi {{owner_name}}, we build websites.",
        )
    )

    fetched = repository.get_by_id(created.id)
    assert fetched is not None
    assert fetched.name == "Website Outreach V1"
    assert fetched.content.startswith("Hi {{owner_name}}")


def test_message_job_repository_relationships_and_status(session_factory):
    campaign_repository = CampaignRepository(session_factory)
    contact_repository = ContactRepository(session_factory)
    template_repository = TemplateRepository(session_factory)
    message_repository = MessageRepository(session_factory)

    campaign = campaign_repository.create(Campaign(name="Campaign C", status=CampaignStatus.READY))
    contact = contact_repository.create(
        Contact(campaign_id=campaign.id, business_name="C1", phone="+3333333333")
    )
    template = template_repository.create(
        Template(name="Template C", content="Hello {{business_name}}", description=None)
    )

    message_job = message_repository.create(
        MessageJob(
            campaign_id=campaign.id,
            contact_id=contact.id,
            template_id=template.id,
            phone=contact.phone,
            message="Hello C1",
            status=MessageStatus.PENDING,
        )
    )

    fetched = message_repository.get_by_id(message_job.id)
    assert fetched is not None
    assert fetched.status == MessageStatus.PENDING
    assert fetched.campaign.name == "Campaign C"
    assert fetched.contact.business_name == "C1"
    assert fetched.template.name == "Template C"
    assert fetched.message == "Hello C1"

    assert message_repository.count_by_status(MessageStatus.PENDING, campaign.id) == 1
    assert message_repository.list_by_campaign(campaign.id)[0].id == message_job.id


def test_foreign_keys_are_enforced(session_factory):
    with session_factory() as session:
        invalid_contact = Contact(campaign_id=9999, business_name="Invalid", phone="+9999999999")
        session.add(invalid_contact)

        with pytest.raises(IntegrityError):
            session.commit()


def test_message_job_duplicate_protection(session_factory):
    campaign_repository = CampaignRepository(session_factory)
    contact_repository = ContactRepository(session_factory)
    template_repository = TemplateRepository(session_factory)
    message_repository = MessageRepository(session_factory)

    campaign = campaign_repository.create(Campaign(name="Campaign D", status=CampaignStatus.READY))
    contact = contact_repository.create(Contact(campaign_id=campaign.id, business_name="D1", phone="+4444444444"))
    template = template_repository.create(Template(name="Template D", content="Hello", description=None))

    message_repository.create(
        MessageJob(
            campaign_id=campaign.id,
            contact_id=contact.id,
            template_id=template.id,
            phone=contact.phone,
            message="Hello",
            status=MessageStatus.PENDING,
        )
    )

    with session_factory() as session:
        session.add(
            MessageJob(
                campaign_id=campaign.id,
                contact_id=contact.id,
                template_id=template.id,
                phone=contact.phone,
                message="Hello again",
                status=MessageStatus.PENDING,
            )
        )

        with pytest.raises(IntegrityError):
            session.commit()