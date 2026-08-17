from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import BinaryIO, TextIO

from app.core.csv_manager import (
    CSVImportResult,
    CSVRowPreview,
    analyze_csv_source,
)
from app.database.connection import session_scope
from app.models.contact import Contact
from app.repositories.contact_repository import ContactRepository


class CSVImportError(ValueError):
    pass


class CSVService:
    def __init__(self, contact_repository: ContactRepository | None = None, default_region: str = "IN") -> None:
        self._contact_repository = contact_repository or ContactRepository()
        self._default_region = default_region

    def validate_csv(self, source: str | Path | bytes | bytearray | TextIO | BinaryIO, campaign_id: int) -> CSVImportResult:
        existing_phones = self._contact_repository.existing_phones_by_campaign(campaign_id)
        return analyze_csv_source(source, default_region=self._default_region, existing_campaign_phones=existing_phones)

    def preview_csv(self, source: str | Path | bytes | bytearray | TextIO | BinaryIO, campaign_id: int) -> CSVImportResult:
        return self.validate_csv(source, campaign_id)

    def import_csv(self, source: str | Path | bytes | bytearray | TextIO | BinaryIO, campaign_id: int) -> CSVImportResult:
        result = self.validate_csv(source, campaign_id)
        if not result.valid_contacts:
            return result

        contacts = [
            Contact(
                campaign_id=campaign_id,
                business_name=record.business_name,
                owner_name=record.owner_name,
                phone=record.phone,
                city=record.city,
                website=record.website,
                instagram=record.instagram,
                email=record.email,
                notes=record.notes,
                extra_data=record.extra_data,
            )
            for record in result.valid_contacts
        ]

        try:
            self._contact_repository.create_many(contacts)
        except Exception as exc:  # pragma: no cover - the test suite exercises rollback behavior
            raise CSVImportError("Unable to import contacts into the database") from exc

        return result