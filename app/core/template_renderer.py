from __future__ import annotations

from dataclasses import dataclass, field
import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.models.contact import Contact


SUPPORTED_VARIABLES = {
	"business_name",
	"owner_name",
	"phone",
	"city",
	"website",
	"instagram",
	"email",
	"notes",
}

_VARIABLE_PATTERN = re.compile(r"{{\s*([^{}]+?)\s*}}")
_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MALFORMED_HINT_PATTERN = re.compile(r"{{{+|}}}+")


@dataclass(slots=True)
class TemplateValidationResult:
	success: bool
	variables: list[str] = field(default_factory=list)
	errors: list[str] = field(default_factory=list)
	warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class TemplateRenderResult:
	success: bool
	message: str = ""
	variables_used: list[str] = field(default_factory=list)
	missing_variables: list[str] = field(default_factory=list)
	warnings: list[str] = field(default_factory=list)
	errors: list[str] = field(default_factory=list)


def extract_variables(template_content: str) -> list[str]:
	seen: set[str] = set()
	variables: list[str] = []

	for match in _VARIABLE_PATTERN.finditer(template_content):
		variable_name = match.group(1).strip()
		if not _IDENTIFIER_PATTERN.match(variable_name):
			continue
		if variable_name not in seen:
			seen.add(variable_name)
			variables.append(variable_name)

	return variables


def _find_placeholder_issues(template_content: str) -> list[str]:
	issues: list[str] = []
	if _MALFORMED_HINT_PATTERN.search(template_content):
		issues.append("Malformed variable syntax detected")

	open_count = template_content.count("{{")
	close_count = template_content.count("}}")
	if open_count != close_count:
		issues.append("Unmatched template variable delimiter detected")

	return issues


def _normalize_contact_context(contact: Contact | Mapping[str, Any]) -> dict[str, Any]:
	if isinstance(contact, Mapping):
		context = dict(contact)
	else:
		context = {
			"business_name": contact.business_name,
			"owner_name": contact.owner_name,
			"phone": contact.phone,
			"city": contact.city,
			"website": contact.website,
			"instagram": contact.instagram,
			"email": contact.email,
			"notes": contact.notes,
			"extra_data": dict(contact.extra_data or {}),
		}

	extra_data = context.get("extra_data") or {}
	if isinstance(extra_data, Mapping):
		for key, value in extra_data.items():
			if isinstance(key, str):
				context.setdefault(key, value)

	return context


def validate_template(template_content: str, allowed_variables: Sequence[str] | None = None) -> TemplateValidationResult:
	if template_content is None or not template_content.strip():
		return TemplateValidationResult(success=False, errors=["Template content cannot be empty"])

	allowed = set(allowed_variables or SUPPORTED_VARIABLES)
	variables = extract_variables(template_content)
	errors = _find_placeholder_issues(template_content)

	for match in _VARIABLE_PATTERN.finditer(template_content):
		variable_name = match.group(1).strip()
		if not _IDENTIFIER_PATTERN.match(variable_name):
			errors.append(f"Invalid variable syntax: {match.group(0)}")
			continue
		if variable_name not in allowed:
			errors.append(f"Unknown variable: {variable_name}")

	success = not errors
	return TemplateValidationResult(success=success, variables=variables, errors=errors)


def render_template(
	template_content: str,
	contact: Contact | Mapping[str, Any],
	allowed_extra_variables: Sequence[str] | None = None,
) -> TemplateRenderResult:
	context = _normalize_contact_context(contact)
	allowed = set(SUPPORTED_VARIABLES)
	if allowed_extra_variables:
		allowed.update(allowed_extra_variables)
	allowed.update(key for key in context.keys() if isinstance(key, str))

	validation = validate_template(template_content, allowed_variables=sorted(allowed))
	if not validation.success:
		return TemplateRenderResult(success=False, errors=validation.errors)

	variables_used = validation.variables
	missing_variables: list[str] = []
	warnings: list[str] = []

	def replace(match: re.Match[str]) -> str:
		variable_name = match.group(1).strip()
		value = context.get(variable_name)
		if value is None:
			missing_variables.append(variable_name)
			if variable_name in {"business_name", "phone"}:
				return ""
			warnings.append(f"{variable_name} is empty")
			return ""

		text = str(value)
		if not text.strip():
			missing_variables.append(variable_name)
			if variable_name in {"business_name", "phone"}:
				return ""
			warnings.append(f"{variable_name} is empty")
			return ""

		return text

	message = _VARIABLE_PATTERN.sub(replace, template_content)

	required_missing = [name for name in missing_variables if name in {"business_name", "phone"}]
	if required_missing:
		return TemplateRenderResult(
			success=False,
			message=message,
			variables_used=variables_used,
			missing_variables=sorted(set(missing_variables)),
			warnings=warnings,
			errors=[f"Required field is missing: {name}" for name in sorted(set(required_missing))],
		)

	return TemplateRenderResult(
		success=True,
		message=message,
		variables_used=variables_used,
		missing_variables=sorted(set(missing_variables)),
		warnings=warnings,
		errors=[],
	)


def render_many(
	template_content: str,
	contacts: Sequence[Contact | Mapping[str, Any]],
	allowed_extra_variables: Sequence[str] | None = None,
) -> list[TemplateRenderResult]:
	return [render_template(template_content, contact, allowed_extra_variables=allowed_extra_variables) for contact in contacts]
