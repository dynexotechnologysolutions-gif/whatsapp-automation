from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.database.connection import get_session_factory
from app.models.contact import Contact


class ContactRepository:
	def __init__(self, session_factory: sessionmaker[Session] | None = None) -> None:
		self._session_factory = session_factory or get_session_factory()

	def create(self, contact: Contact) -> Contact:
		with self._session_factory() as session:
			session.add(contact)
			session.commit()
			session.refresh(contact)
			return contact

	def create_many(self, contacts: Sequence[Contact]) -> list[Contact]:
		contact_list = list(contacts)
		with self._session_factory() as session:
			session.add_all(contact_list)
			session.commit()
			for contact in contact_list:
				session.refresh(contact)
			return contact_list

	def get_by_id(self, contact_id: int) -> Contact | None:
		with self._session_factory() as session:
			return session.get(Contact, contact_id)

	def list_by_campaign(self, campaign_id: int) -> list[Contact]:
		with self._session_factory() as session:
			statement: Select[tuple[Contact]] = (
				select(Contact)
				.where(Contact.campaign_id == campaign_id)
				.order_by(Contact.id.asc())
			)
			return list(session.scalars(statement).all())

	def count_by_campaign(self, campaign_id: int) -> int:
		with self._session_factory() as session:
			statement = select(func.count(Contact.id)).where(Contact.campaign_id == campaign_id)
			return int(session.scalar(statement) or 0)

	def exists_by_phone_and_campaign(self, campaign_id: int, phone: str) -> bool:
		with self._session_factory() as session:
			statement = select(func.count(Contact.id)).where(
				Contact.campaign_id == campaign_id,
				Contact.phone == phone,
			)
			return bool(session.scalar(statement) or 0)

	def existing_phones_by_campaign(self, campaign_id: int) -> set[str]:
		with self._session_factory() as session:
			statement = select(Contact.phone).where(Contact.campaign_id == campaign_id)
			return {phone for phone in session.scalars(statement).all() if phone}

	def count_total(self) -> int:
		with self._session_factory() as session:
			return int(session.scalar(select(func.count(Contact.id))) or 0)

	def count_by_campaign_ids(self, campaign_ids: Sequence[int]) -> dict[int, int]:
		"""Return contact counts per campaign in one grouped query."""
		if not campaign_ids:
			return {}
		statement = (
			select(Contact.campaign_id, func.count(Contact.id))
			.where(Contact.campaign_id.in_(campaign_ids))
			.group_by(Contact.campaign_id)
		)
		with self._session_factory() as session:
			return dict(session.execute(statement).all())
