from __future__ import annotations

import pytest

from app.database.connection import get_session_factory, initialize_database
from app.models import CampaignStatus
from app.models.campaign import Campaign
from app.models.contact import Contact
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.contact_repository import ContactRepository
from app.repositories.template_repository import TemplateRepository
from app.services.template_service import TemplateService


def _database_url(tmp_path) -> str:
    return f"sqlite:///{(tmp_path / 'app.db').as_posix()}"


@pytest.fixture()
def template_service(tmp_path):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)
    session_factory = get_session_factory(database_url)
    return TemplateService(TemplateRepository(session_factory))


@pytest.fixture()
def campaign_and_contact(tmp_path):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)
    session_factory = get_session_factory(database_url)
    campaign_repository = CampaignRepository(session_factory)
    contact_repository = ContactRepository(session_factory)
    campaign = campaign_repository.create(Campaign(name="Template Campaign", status=CampaignStatus.DRAFT))
    contact = contact_repository.create(
        Contact(
            campaign_id=campaign.id,
            business_name="ABC Fashion",
            owner_name="Ravi",
            phone="+919876543210",
            city="Chennai",
            website="https://example.com",
            instagram="@abcfashion",
            email="RAVI@EXAMPLE.COM",
            notes="Top store",
            extra_data={"category": "Fashion", "custom_field": "Value"},
        )
    )
    return campaign, contact


def test_template_crud(template_service):
    created = template_service.create_template(
        name="Website Outreach V1",
        description="Default outreach template",
        content="Hi {{owner_name}}, I found {{business_name}}.",
    )

    fetched = template_service.get_template(created.id)
    assert fetched is not None
    assert fetched.name == "Website Outreach V1"

    updated = template_service.update_template(created.id, name="Website Outreach V2", content="Hi {{business_name}}")
    assert updated is not None
    assert updated.name == "Website Outreach V2"

    listed = template_service.list_templates()
    assert len(listed) == 1
    assert listed[0].id == created.id

    assert template_service.delete_template(created.id) is True
    assert template_service.get_template(created.id) is None


def test_variable_extraction_is_deterministic(template_service):
    variables = template_service.extract_variables("Hi {{owner_name}}, {{business_name}} {{business_name}}")
    assert variables == ["owner_name", "business_name"]


def test_variable_whitespace_is_supported(template_service):
    result = template_service.validate_template("Hi {{ owner_name }}, welcome to {{ business_name }}.")
    assert result.success is True
    assert result.variables == ["owner_name", "business_name"]


def test_unknown_variable_is_rejected(template_service):
    result = template_service.validate_template("Hi {{customer_name}}")
    assert result.success is False
    assert "Unknown variable: customer_name" in result.errors


def test_malformed_variable_is_rejected(template_service):
    for content in ["{{owner_name", "owner_name}}", "{{{owner_name}}}"]:
        result = template_service.validate_template(content)
        assert result.success is False
        assert result.errors


def test_empty_template_is_rejected(template_service):
    result = template_service.validate_template("   ")
    assert result.success is False
    assert "Template content cannot be empty" in result.errors


def test_render_template_replaces_values_and_preserves_formatting(template_service, campaign_and_contact):
    _, contact = campaign_and_contact
    content = "Hi {{owner_name}},\n\nI came across {{business_name}} in {{city}}.\nVisit {{website}}"

    result = template_service.render_template(content, contact)

    assert result.success is True
    assert result.message == "Hi Ravi,\n\nI came across ABC Fashion in Chennai.\nVisit https://example.com"
    assert result.variables_used == ["owner_name", "business_name", "city", "website"]
    assert result.warnings == []


def test_missing_optional_fields_produce_warnings(template_service):
    contact = Contact(
        campaign_id=1,
        business_name="ABC Fashion",
        owner_name=None,
        phone="+919876543210",
        city=None,
        website=None,
        instagram=None,
        email=None,
        notes=None,
        extra_data={},
    )

    result = template_service.render_template("Hi {{owner_name}}, {{business_name}}", contact)

    assert result.success is True
    assert result.message == "Hi , ABC Fashion"
    assert "owner_name is empty" in result.warnings


def test_missing_required_field_fails(template_service):
    contact = Contact(
        campaign_id=1,
        business_name="",
        owner_name="Ravi",
        phone="",
        city=None,
        website=None,
        instagram=None,
        email=None,
        notes=None,
        extra_data={},
    )

    result = template_service.render_template("Hi {{business_name}} / {{phone}}", contact)

    assert result.success is False
    assert "Required field is missing: business_name" in result.errors
    assert "Required field is missing: phone" in result.errors


def test_unicode_emojis_newlines_and_urls_are_preserved(template_service, campaign_and_contact):
    _, contact = campaign_and_contact
    content = "Hi 👋 {{owner_name}}\nURL: https://example.com/?a=1&b=2"

    result = template_service.render_template(content, contact)

    assert result.success is True
    assert "👋" in result.message
    assert "https://example.com/?a=1&b=2" in result.message
    assert "\n" in result.message


def test_bulk_rendering(template_service, campaign_and_contact):
    _, contact = campaign_and_contact
    second = Contact(
        campaign_id=contact.campaign_id,
        business_name="XYZ Boutique",
        owner_name="Priya",
        phone="+919876543211",
        city="Chennai",
        website="https://example.org",
        instagram="@xyz",
        email="priya@example.org",
        notes="",
        extra_data={},
    )

    results = template_service.preview_many(
        template_service.create_template("Bulk", "Hi {{owner_name}}, {{business_name}}.").id,
        [contact, second],
    )

    assert len(results) == 2
    assert results[0].message == "Hi Ravi, ABC Fashion."
    assert results[1].message == "Hi Priya, XYZ Boutique."


def test_preview_uses_template_id_and_contact(template_service, campaign_and_contact):
    _, contact = campaign_and_contact
    template = template_service.create_template("Preview Template", "Hi {{owner_name}}, {{business_name}} in {{city}}.")

    result = template_service.preview_template(template.id, contact)

    assert result.success is True
    assert result.message == "Hi Ravi, ABC Fashion in Chennai."


def test_extra_data_variables_can_be_rendered_safely(template_service, campaign_and_contact):
    _, contact = campaign_and_contact
    result = template_service.render_template("Category: {{category}} / {{custom_field}}", contact)

    assert result.success is True
    assert result.message == "Category: Fashion / Value"


def test_malicious_expression_is_not_executed(template_service):
    result = template_service.validate_template("{{__import__('os').system('calc')}}")
    assert result.success is False
    assert result.errors