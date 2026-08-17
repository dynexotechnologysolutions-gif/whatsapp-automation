from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from app.core.template_renderer import render_many
from app.models.contact import Contact


@dataclass(slots=True)
class MessageSnapshot:
	contact_id: int
	phone: str
	message: str
	success: bool
	errors: list[str] = field(default_factory=list)
	warnings: list[str] = field(default_factory=list)


def generate_message_snapshots(template_content: str, contacts: Sequence[Contact]) -> list[MessageSnapshot]:
	"""Render a template against every contact and snapshot the final message.

	The rendered text is a permanent snapshot: later template edits never mutate
	an already-created MessageJob. Contacts whose render fails are still returned
	with ``success=False`` so the caller can abort the queue operation atomically.
	"""
	results = render_many(template_content, contacts)

	snapshots: list[MessageSnapshot] = []
	for contact, result in zip(contacts, results, strict=False):
		snapshots.append(
			MessageSnapshot(
				contact_id=contact.id,
				phone=contact.phone,
				message=result.message,
				success=result.success,
				errors=list(result.errors),
				warnings=list(result.warnings),
			)
		)
	return snapshots
