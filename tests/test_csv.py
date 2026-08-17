from __future__ import annotations

from pathlib import Path

import pytest

from app.database.connection import get_session_factory, initialize_database
from app.models import CampaignStatus
from app.models.campaign import Campaign
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.contact_repository import ContactRepository
from app.services.csv_service import CSVImportError, CSVService


def _database_url(tmp_path) -> str:
    return f"sqlite:///{(tmp_path / 'app.db').as_posix()}"


def _write_csv(tmp_path, name: str, content: str) -> Path:
    file_path = tmp_path / name
    file_path.write_text(content, encoding="utf-8")
    return file_path


@pytest.fixture()
def csv_service(tmp_path):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)
    session_factory = get_session_factory(database_url)
    repository = ContactRepository(session_factory)
    return CSVService(repository)


@pytest.fixture()
def campaign_id(tmp_path):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)
    session_factory = get_session_factory(database_url)
    repository = CampaignRepository(session_factory)
    campaign = repository.create(Campaign(name="Campaign CSV", status=CampaignStatus.DRAFT))
    return campaign.id, database_url


def test_validate_csv_with_alias_columns(tmp_path):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)
    session_factory = get_session_factory(database_url)
    campaign = CampaignRepository(session_factory).create(Campaign(name="Alias Campaign", status=CampaignStatus.DRAFT))
    service = CSVService(ContactRepository(session_factory))

    csv_file = _write_csv(
        tmp_path,
        "valid.csv",
        "Business Name,Phone Number,Owner Name,City,Website,Instagram,Email,Notes,Category\n"
        "ABC Fashion,9876543210,Ravi,Chennai,https://example.com,@abc,fashion@example.com,Top store,Fashion\n"
        "XYZ Textiles,+919876543211,Kumar,Coimbatore,https://example.com,@xyz,textiles@example.com,New store,Textile\n",
    )

    result = service.validate_csv(csv_file, campaign.id)

    assert result.total_rows == 2
    assert result.valid_rows == 2
    assert result.invalid_rows == 0
    assert result.duplicate_rows == 0
    assert result.existing_rows == 0
    assert result.preview_rows[0].phone == "+919876543210"
    assert result.preview_rows[0].status == "VALID"
    assert result.valid_contacts[0].extra_data["category"] == "Fashion"


def test_missing_required_columns_raises(tmp_path):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)
    session_factory = get_session_factory(database_url)
    campaign = CampaignRepository(session_factory).create(Campaign(name="Campaign Missing", status=CampaignStatus.DRAFT))
    service = CSVService(ContactRepository(session_factory))

    csv_file = _write_csv(tmp_path, "missing_phone.csv", "business_name\nABC Fashion\n")

    with pytest.raises(ValueError, match="Missing required columns"):
        service.validate_csv(csv_file, campaign.id)


def test_empty_csv_raises(tmp_path):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)
    session_factory = get_session_factory(database_url)
    campaign = CampaignRepository(session_factory).create(Campaign(name="Campaign Empty", status=CampaignStatus.DRAFT))
    service = CSVService(ContactRepository(session_factory))

    csv_file = _write_csv(tmp_path, "empty.csv", "")

    with pytest.raises(ValueError, match="empty"):
        service.validate_csv(csv_file, campaign.id)


@pytest.mark.parametrize(
    "phone_input,expected",
    [
        ("9876543210", "+919876543210"),
        ("+919876543210", "+919876543210"),
        ("919876543210", "+919876543210"),
        ("+91 98765 43210", "+919876543210"),
        ("09876543210", "+919876543210"),
    ],
)
def test_phone_formats_are_normalized(tmp_path, phone_input, expected):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)
    session_factory = get_session_factory(database_url)
    campaign = CampaignRepository(session_factory).create(Campaign(name="Campaign Phones", status=CampaignStatus.DRAFT))
    service = CSVService(ContactRepository(session_factory))

    csv_file = _write_csv(tmp_path, "phones.csv", f"business_name,phone\nABC Fashion,{phone_input}\n")

    result = service.validate_csv(csv_file, campaign.id)

    assert result.valid_rows == 1
    assert result.valid_contacts[0].phone == expected


def test_invalid_phone_is_skipped(tmp_path):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)
    session_factory = get_session_factory(database_url)
    campaign = CampaignRepository(session_factory).create(Campaign(name="Campaign Invalid", status=CampaignStatus.DRAFT))
    service = CSVService(ContactRepository(session_factory))

    csv_file = _write_csv(tmp_path, "invalid.csv", "business_name,phone\nABC Fashion,12345\n")

    result = service.validate_csv(csv_file, campaign.id)

    assert result.invalid_rows == 1
    assert result.skipped_rows == 1
    assert result.preview_rows[0].status == "INVALID"


def test_duplicate_within_csv_is_detected(tmp_path):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)
    session_factory = get_session_factory(database_url)
    campaign = CampaignRepository(session_factory).create(Campaign(name="Campaign Dupes", status=CampaignStatus.DRAFT))
    service = CSVService(ContactRepository(session_factory))

    csv_file = _write_csv(
        tmp_path,
        "dupes.csv",
        "business_name,phone\nABC Fashion,9876543210\nXYZ Fashion,+919876543210\n",
    )

    result = service.validate_csv(csv_file, campaign.id)

    assert result.valid_rows == 1
    assert result.duplicate_rows == 1
    assert result.preview_rows[1].status == "DUPLICATE"


def test_existing_campaign_contact_is_skipped(tmp_path):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)
    session_factory = get_session_factory(database_url)
    campaign_repository = CampaignRepository(session_factory)
    contact_repository = ContactRepository(session_factory)
    campaign = campaign_repository.create(Campaign(name="Campaign Existing", status=CampaignStatus.DRAFT))
    contact_repository.create(
        __import__("app.models.contact", fromlist=["Contact"]).Contact(
            campaign_id=campaign.id,
            business_name="Existing",
            phone="+919876543210",
        )
    )
    service = CSVService(contact_repository)

    csv_file = _write_csv(tmp_path, "existing.csv", "business_name,phone\nABC Fashion,9876543210\n")

    result = service.validate_csv(csv_file, campaign.id)

    assert result.existing_rows == 1
    assert result.valid_rows == 0
    assert result.preview_rows[0].status == "EXISTING"


def test_cross_campaign_duplicate_is_allowed(tmp_path):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)
    session_factory = get_session_factory(database_url)
    campaign_repository = CampaignRepository(session_factory)
    contact_repository = ContactRepository(session_factory)
    campaign_a = campaign_repository.create(Campaign(name="Campaign A", status=CampaignStatus.DRAFT))
    campaign_b = campaign_repository.create(Campaign(name="Campaign B", status=CampaignStatus.DRAFT))

    contact_repository.create(
        __import__("app.models.contact", fromlist=["Contact"]).Contact(
            campaign_id=campaign_a.id,
            business_name="Existing",
            phone="+919876543210",
        )
    )

    service = CSVService(contact_repository)
    csv_file = _write_csv(tmp_path, "campaign_b.csv", "business_name,phone\nABC Fashion,9876543210\n")

    result = service.validate_csv(csv_file, campaign_b.id)

    assert result.valid_rows == 1
    assert result.existing_rows == 0


def test_optional_and_additional_columns_are_preserved(tmp_path):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)
    session_factory = get_session_factory(database_url)
    campaign = CampaignRepository(session_factory).create(Campaign(name="Campaign Extras", status=CampaignStatus.DRAFT))
    service = CSVService(ContactRepository(session_factory))

    csv_file = _write_csv(
        tmp_path,
        "extras.csv",
        "business_name,phone,custom_field,another_field\nABC Fashion,9876543210,Value 1,Value 2\n",
    )

    result = service.validate_csv(csv_file, campaign.id)

    assert result.valid_rows == 1
    assert result.valid_contacts[0].extra_data["custom_field"] == "Value 1"
    assert result.valid_contacts[0].extra_data["another_field"] == "Value 2"


def test_import_is_transactional_on_database_failure(tmp_path, monkeypatch):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)
    session_factory = get_session_factory(database_url)
    campaign_repository = CampaignRepository(session_factory)
    contact_repository = ContactRepository(session_factory)
    campaign = campaign_repository.create(Campaign(name="Campaign Rollback", status=CampaignStatus.DRAFT))
    service = CSVService(contact_repository)

    csv_file = _write_csv(
        tmp_path,
        "rollback.csv",
        "business_name,phone\nABC Fashion,9876543210\nXYZ Fashion,9876543211\n",
    )

    def fail_create_many(_contacts):
        raise RuntimeError("database down")

    monkeypatch.setattr(contact_repository, "create_many", fail_create_many)

    with pytest.raises(CSVImportError):
        service.import_csv(csv_file, campaign.id)

    assert contact_repository.count_by_campaign(campaign.id) == 0


def test_import_result_counts_are_consistent(tmp_path):
    database_url = _database_url(tmp_path)
    initialize_database(database_url)
    session_factory = get_session_factory(database_url)
    campaign_repository = CampaignRepository(session_factory)
    contact_repository = ContactRepository(session_factory)
    campaign = campaign_repository.create(Campaign(name="Campaign Counts", status=CampaignStatus.DRAFT))
    contact_repository.create(
        __import__("app.models.contact", fromlist=["Contact"]).Contact(
            campaign_id=campaign.id,
            business_name="Existing",
            phone="+919876543211",
        )
    )
    service = CSVService(contact_repository)

    csv_file = _write_csv(
        tmp_path,
        "counts.csv",
        "business_name,phone\nABC Fashion,9876543210\nXYZ Fashion,9876543210\nInvalid Store,12345\nExisting Store,+919876543211\n",
    )

    result = service.validate_csv(csv_file, campaign.id)

    assert result.total_rows == 4
    assert result.valid_rows == 1
    assert result.invalid_rows == 1
    assert result.duplicate_rows == 1
    assert result.existing_rows == 1
    assert result.skipped_rows == 3
    assert result.imported_rows == 1