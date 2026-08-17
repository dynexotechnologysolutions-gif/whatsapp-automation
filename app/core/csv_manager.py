from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from io import BytesIO, StringIO
from pathlib import Path
import csv
import re
from typing import Any, BinaryIO, TextIO

import pandas as pd
import phonenumbers


REQUIRED_COLUMNS = {"business_name", "phone"}

_COLUMN_ALIASES: dict[str, str] = {
	"business_name": "business_name",
	"businessname": "business_name",
	"business_name_": "business_name",
	"business name": "business_name",
	"company_name": "business_name",
	"company name": "business_name",
	"phone": "phone",
	"phone_number": "phone",
	"phone number": "phone",
	"mobile": "phone",
	"mobile_number": "phone",
	"mobile number": "phone",
	"owner_name": "owner_name",
	"owner name": "owner_name",
	"ownername": "owner_name",
	"city": "city",
	"website": "website",
	"web site": "website",
	"instagram": "instagram",
	"instagram_handle": "instagram",
	"instagram handle": "instagram",
	"email": "email",
	"e-mail": "email",
	"notes": "notes",
	"note": "notes",
}

KNOWN_CONTACT_FIELDS = {
	"business_name",
	"owner_name",
	"phone",
	"city",
	"website",
	"instagram",
	"email",
	"notes",
}


def normalize_column_name(column_name: str) -> str:
	normalized = column_name.strip().lower()
	normalized = re.sub(r"[^a-z0-9]+", "_", normalized)
	normalized = re.sub(r"_+", "_", normalized).strip("_")
	return _COLUMN_ALIASES.get(normalized, normalized)


def normalize_value(value: object, *, lowercase: bool = False) -> str | None:
	if value is None:
		return None

	if pd.isna(value):
		return None

	text = str(value).strip()
	if not text:
		return None

	return text.lower() if lowercase else text


def normalize_phone_number(raw_phone: object, default_region: str = "IN") -> tuple[str | None, str]:
	phone_text = normalize_value(raw_phone)
	if phone_text is None:
		return None, "MISSING"

	candidate = re.sub(r"[\s\-().]+", "", phone_text)
	if candidate.startswith("00"):
		candidate = "+" + candidate[2:]

	try:
		if candidate.startswith("+"):
			parsed = phonenumbers.parse(candidate, None)
		else:
			parsed = phonenumbers.parse(candidate, default_region)
	except phonenumbers.NumberParseException:
		return None, "INVALID"

	if not phonenumbers.is_possible_number(parsed) or not phonenumbers.is_valid_number(parsed):
		return None, "INVALID"

	return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164), "VALID"


def _read_text_from_source(source: str | Path | bytes | bytearray | TextIO | BinaryIO) -> tuple[str, str]:
	if isinstance(source, Path):
		return source.read_text(encoding="utf-8-sig"), source.name

	if isinstance(source, (str,)):
		path = Path(source)
		if path.exists():
			return path.read_text(encoding="utf-8-sig"), path.name
		return source, "<memory>"

	if isinstance(source, (bytes, bytearray)):
		return bytes(source).decode("utf-8-sig"), "<memory>"

	if hasattr(source, "read"):
		raw = source.read()
		if isinstance(raw, bytes):
			return raw.decode("utf-8-sig"), getattr(source, "name", "<memory>")
		return str(raw), getattr(source, "name", "<memory>")

	raise TypeError("Unsupported CSV source type")


def _load_dataframe_from_source(source: str | Path | bytes | bytearray | TextIO | BinaryIO) -> tuple[pd.DataFrame, str]:
	text, source_name = _read_text_from_source(source)
	if not text.strip():
		raise ValueError("CSV file is empty")

	try:
		frame = pd.read_csv(StringIO(text), dtype=str, keep_default_na=False)
	except pd.errors.EmptyDataError as exc:
		raise ValueError("CSV file is empty") from exc
	except Exception as exc:
		raise ValueError("Unable to read CSV file") from exc

	if frame.empty:
		raise ValueError("CSV file contains no data rows")

	return frame, source_name


@dataclass(slots=True)
class CSVRowPreview:
	row_number: int
	business_name: str | None
	phone: str | None
	status: str
	reason: str | None = None


@dataclass(slots=True)
class CSVContactRecord:
	business_name: str
	owner_name: str | None
	phone: str
	city: str | None = None
	website: str | None = None
	instagram: str | None = None
	email: str | None = None
	notes: str | None = None
	extra_data: dict[str, Any] = field(default_factory=dict)
	source_row_number: int = 0


@dataclass(slots=True)
class CSVImportIssue:
	row_number: int | None
	status: str
	reason: str
	phone: str | None = None
	business_name: str | None = None


@dataclass(slots=True)
class CSVImportResult:
	source_name: str
	total_rows: int = 0
	valid_rows: int = 0
	invalid_rows: int = 0
	duplicate_rows: int = 0
	existing_rows: int = 0
	imported_rows: int = 0
	skipped_rows: int = 0
	errors: list[CSVImportIssue] = field(default_factory=list)
	warnings: list[CSVImportIssue] = field(default_factory=list)
	preview_rows: list[CSVRowPreview] = field(default_factory=list)
	valid_contacts: list[CSVContactRecord] = field(default_factory=list)


def _resolve_columns(columns: Sequence[str]) -> tuple[dict[str, str], list[CSVImportIssue], set[str]]:
	mapping: dict[str, str] = {}
	issues: list[CSVImportIssue] = []
	seen_canonical: dict[str, str] = {}
	unknown_columns: set[str] = set()

	for raw_column in columns:
		canonical = normalize_column_name(raw_column)
		if canonical in seen_canonical and seen_canonical[canonical] != raw_column:
			issues.append(
				CSVImportIssue(
					row_number=None,
					status="ERROR",
					reason=f"Ambiguous column mapping for '{raw_column}'",
				)
			)
			continue

		if canonical in REQUIRED_COLUMNS or canonical in KNOWN_CONTACT_FIELDS:
			mapping[raw_column] = canonical
			seen_canonical[canonical] = raw_column
			continue

		mapping[raw_column] = canonical
		unknown_columns.add(canonical)

	return mapping, issues, unknown_columns


def analyze_csv_source(
	source: str | Path | bytes | bytearray | TextIO | BinaryIO,
	*,
	default_region: str = "IN",
	existing_campaign_phones: Iterable[str] | None = None,
) -> CSVImportResult:
	frame, source_name = _load_dataframe_from_source(source)
	if frame.shape[0] <= 0:
		raise ValueError("CSV file contains no data rows")

	column_mapping, mapping_issues, unknown_columns = _resolve_columns(list(frame.columns))
	normalized_columns = set(column_mapping.values())
	missing_required = REQUIRED_COLUMNS - normalized_columns
	if missing_required:
		raise ValueError(f"Missing required columns: {', '.join(sorted(missing_required))}")

	result = CSVImportResult(source_name=source_name)
	result.warnings.extend(mapping_issues)
	if unknown_columns:
		result.warnings.append(
			CSVImportIssue(
				row_number=None,
				status="WARNING",
				reason=f"Preserving additional columns: {', '.join(sorted(unknown_columns))}",
			)
		)

	existing_phone_set = {normalize_phone_number(phone, default_region=default_region)[0] for phone in (existing_campaign_phones or [])}
	existing_phone_set.discard(None)

	seen_csv_phones: set[str] = set()

	for index, row in enumerate(frame.to_dict(orient="records"), start=2):
		result.total_rows += 1

		row_data = {column_mapping[column]: row[column] for column in frame.columns}
		business_name = normalize_value(row_data.get("business_name"))
		owner_name = normalize_value(row_data.get("owner_name"))
		city = normalize_value(row_data.get("city"))
		website = normalize_value(row_data.get("website"))
		instagram = normalize_value(row_data.get("instagram"))
		email = normalize_value(row_data.get("email"), lowercase=True)
		notes = normalize_value(row_data.get("notes"))
		phone, phone_status = normalize_phone_number(row_data.get("phone"), default_region=default_region)

		extra_data = {
			column_mapping[column]: normalize_value(value)
			for column, value in row.items()
			if column_mapping[column] not in KNOWN_CONTACT_FIELDS
		}

		preview_phone = phone or normalize_value(row_data.get("phone"))

		if not business_name:
			result.invalid_rows += 1
			result.skipped_rows += 1
			result.preview_rows.append(
				CSVRowPreview(index, None, preview_phone, "INVALID", "Missing business name")
			)
			result.errors.append(
				CSVImportIssue(index, "INVALID", "Missing business name", phone=preview_phone, business_name=None)
			)
			continue

		if phone_status == "MISSING":
			result.invalid_rows += 1
			result.skipped_rows += 1
			result.preview_rows.append(CSVRowPreview(index, business_name, None, "INVALID", "Missing phone number"))
			result.errors.append(
				CSVImportIssue(index, "INVALID", "Missing phone number", phone=None, business_name=business_name)
			)
			continue

		if phone_status == "INVALID" or phone is None:
			result.invalid_rows += 1
			result.skipped_rows += 1
			result.preview_rows.append(
				CSVRowPreview(index, business_name, preview_phone, "INVALID", "Invalid phone number")
			)
			result.errors.append(
				CSVImportIssue(index, "INVALID", "Invalid phone number", phone=preview_phone, business_name=business_name)
			)
			continue

		if phone in seen_csv_phones:
			result.duplicate_rows += 1
			result.skipped_rows += 1
			result.preview_rows.append(
				CSVRowPreview(index, business_name, phone, "DUPLICATE", "Duplicate phone number in CSV")
			)
			result.warnings.append(
				CSVImportIssue(index, "DUPLICATE", "Duplicate phone number in CSV", phone=phone, business_name=business_name)
			)
			continue

		if phone in existing_phone_set:
			result.existing_rows += 1
			result.skipped_rows += 1
			result.preview_rows.append(
				CSVRowPreview(index, business_name, phone, "EXISTING", "Contact already exists in this campaign")
			)
			result.warnings.append(
				CSVImportIssue(index, "EXISTING", "Contact already exists in this campaign", phone=phone, business_name=business_name)
			)
			continue

		seen_csv_phones.add(phone)
		result.valid_rows += 1
		result.preview_rows.append(CSVRowPreview(index, business_name, phone, "VALID", None))
		result.valid_contacts.append(
			CSVContactRecord(
				business_name=business_name,
				owner_name=owner_name,
				phone=phone,
				city=city,
				website=website,
				instagram=instagram,
				email=email,
				notes=notes,
				extra_data=extra_data,
				source_row_number=index,
			)
		)

	result.imported_rows = result.valid_rows
	return result
