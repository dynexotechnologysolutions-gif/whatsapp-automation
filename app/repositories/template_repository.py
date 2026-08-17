from __future__ import annotations

from sqlalchemy import Select, select
from sqlalchemy.orm import Session, sessionmaker

from app.database.connection import get_session_factory
from app.models.template import Template


class TemplateRepository:
	def __init__(self, session_factory: sessionmaker[Session] | None = None) -> None:
		self._session_factory = session_factory or get_session_factory()

	def create(self, template: Template) -> Template:
		with self._session_factory() as session:
			session.add(template)
			session.commit()
			session.refresh(template)
			return template

	def get_by_id(self, template_id: int) -> Template | None:
		with self._session_factory() as session:
			return session.get(Template, template_id)

	def list(self) -> list[Template]:
		with self._session_factory() as session:
			statement: Select[tuple[Template]] = select(Template).order_by(Template.created_at.desc())
			return list(session.scalars(statement).all())

	def update(self, template_id: int, **changes: object) -> Template | None:
		with self._session_factory() as session:
			template = session.get(Template, template_id)
			if template is None:
				return None

			for field_name, value in changes.items():
				setattr(template, field_name, value)

			session.commit()
			session.refresh(template)
			return template

	def delete(self, template_id: int) -> bool:
		with self._session_factory() as session:
			template = session.get(Template, template_id)
			if template is None:
				return False

			session.delete(template)
			session.commit()
			return True
