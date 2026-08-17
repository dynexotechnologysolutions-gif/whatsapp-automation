from __future__ import annotations

from collections.abc import Sequence

from app.core.template_renderer import (
	SUPPORTED_VARIABLES,
	TemplateRenderResult,
	TemplateValidationResult,
	extract_variables,
	render_many,
	render_template,
	validate_template,
)
from app.models.contact import Contact
from app.models.template import Template
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.message_repository import MessageRepository
from app.repositories.template_repository import TemplateRepository


class TemplateService:
	def __init__(
		self,
		template_repository: TemplateRepository | None = None,
		message_repository: MessageRepository | None = None,
		campaign_repository: CampaignRepository | None = None,
	) -> None:
		self._template_repository = template_repository or TemplateRepository()
		self._message_repository = message_repository or MessageRepository()
		self._campaign_repository = campaign_repository or CampaignRepository()

	def create_template(self, name: str, content: str, description: str | None = None) -> Template:
		validation = self.validate_template(content)
		if not validation.success:
			raise ValueError("; ".join(validation.errors))

		return self._template_repository.create(
			Template(name=name.strip(), description=description.strip() if description else None, content=content)
		)

	def get_template(self, template_id: int) -> Template | None:
		return self._template_repository.get_by_id(template_id)

	def list_templates(self) -> list[Template]:
		return self._template_repository.list()

	def update_template(
		self,
		template_id: int,
		*,
		name: str | None = None,
		description: str | None = None,
		content: str | None = None,
	) -> Template | None:
		changes: dict[str, object] = {}
		if name is not None:
			changes["name"] = name.strip()
		if description is not None:
			changes["description"] = description.strip() if description else None
		if content is not None:
			validation = self.validate_template(content)
			if not validation.success:
				raise ValueError("; ".join(validation.errors))
			changes["content"] = content

		if not changes:
			return self.get_template(template_id)

		return self._template_repository.update(template_id, **changes)

	def delete_template(self, template_id: int) -> bool:
		return self._template_repository.delete(template_id)

	def get_template_usage(self, template_id: int) -> tuple[int, int]:
		"""Return (message_job_count, campaign_count) that reference a template."""
		return (
			self._message_repository.count_by_template(template_id),
			self._campaign_repository.count_by_template(template_id),
		)

	def delete_template_safe(self, template_id: int) -> bool:
		"""Delete a template unless it is referenced by a campaign or message job.

		Raises ValueError with a descriptive message when the template is still
		in use, mirroring the RESTRICT constraint on message_jobs.template_id.
		"""
		template = self.get_template(template_id)
		if template is None:
			return False

		job_count, campaign_count = self.get_template_usage(template_id)
		if campaign_count or job_count:
			parts = []
			if campaign_count:
				parts.append(f"{campaign_count} campaign(s)")
			if job_count:
				parts.append(f"{job_count} message job(s)")
			raise ValueError(f"Template is in use by {' and '.join(parts)} and cannot be deleted.")

		return self._template_repository.delete(template_id)

	def validate_template(
		self,
		content: str,
		allowed_variables: Sequence[str] | None = None,
	) -> TemplateValidationResult:
		return validate_template(content, allowed_variables=allowed_variables or sorted(SUPPORTED_VARIABLES))

	def extract_variables(self, content: str) -> list[str]:
		return extract_variables(content)

	def render_template(
		self,
		content: str,
		contact: Contact,
		allowed_extra_variables: Sequence[str] | None = None,
	) -> TemplateRenderResult:
		return render_template(content, contact, allowed_extra_variables=allowed_extra_variables)

	def preview_template(
		self,
		template_id: int,
		contact: Contact,
		allowed_extra_variables: Sequence[str] | None = None,
	) -> TemplateRenderResult:
		template = self.get_template(template_id)
		if template is None:
			return TemplateRenderResult(success=False, errors=["Template not found"])

		if allowed_extra_variables is None and isinstance(contact.extra_data, dict):
			allowed_extra_variables = sorted(name for name in contact.extra_data.keys() if isinstance(name, str))

		return render_template(template.content, contact, allowed_extra_variables=allowed_extra_variables)

	def preview_many(self, template_id: int, contacts: Sequence[Contact]) -> list[TemplateRenderResult]:
		template = self.get_template(template_id)
		if template is None:
			return [TemplateRenderResult(success=False, errors=["Template not found"])]

		return render_many(template.content, contacts)
