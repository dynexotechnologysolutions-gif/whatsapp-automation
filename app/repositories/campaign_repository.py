from __future__ import annotations

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm import selectinload

from app.database.connection import get_session_factory
from app.models import CampaignStatus
from app.models.campaign import Campaign


class CampaignRepository:
	def __init__(self, session_factory: sessionmaker[Session] | None = None) -> None:
		self._session_factory = session_factory or get_session_factory()

	@property
	def session_factory(self) -> sessionmaker[Session]:
		return self._session_factory

	def create(self, campaign: Campaign) -> Campaign:
		with self._session_factory() as session:
			session.add(campaign)
			session.commit()
			session.refresh(campaign)
			return campaign

	def get_by_id(self, campaign_id: int) -> Campaign | None:
		with self._session_factory() as session:
			statement: Select[tuple[Campaign]] = (
				select(Campaign).options(selectinload(Campaign.template)).where(Campaign.id == campaign_id)
			)
			return session.scalars(statement).first()

	def get_by_name(self, name: str) -> Campaign | None:
		with self._session_factory() as session:
			statement: Select[tuple[Campaign]] = (
				select(Campaign).options(selectinload(Campaign.template)).where(Campaign.name == name)
			)
			return session.scalars(statement).first()

	def list(self) -> list[Campaign]:
		with self._session_factory() as session:
			statement: Select[tuple[Campaign]] = (
				select(Campaign)
				.options(selectinload(Campaign.template))
				.order_by(Campaign.created_at.desc())
			)
			return list(session.scalars(statement).all())

	def update(self, campaign_id: int, *, session: Session | None = None, **changes: object) -> Campaign | None:
		if session is not None:
			campaign = session.get(Campaign, campaign_id)
			if campaign is None:
				return None

			for field_name, value in changes.items():
				setattr(campaign, field_name, value)
			return campaign

		with self._session_factory() as session:
			campaign = session.scalars(
				select(Campaign).options(selectinload(Campaign.template)).where(Campaign.id == campaign_id)
			).first()
			if campaign is None:
				return None

			for field_name, value in changes.items():
				setattr(campaign, field_name, value)

			session.commit()
			session.refresh(campaign)
			return campaign

	def delete(self, campaign_id: int) -> bool:
		with self._session_factory() as session:
			campaign = session.get(Campaign, campaign_id)
			if campaign is None:
				return False

			session.delete(campaign)
			session.commit()
			return True

	def count_total(self) -> int:
		with self._session_factory() as session:
			return int(session.scalar(select(func.count(Campaign.id))) or 0)

	def count_by_status(self, status: CampaignStatus) -> int:
		with self._session_factory() as session:
			statement = select(func.count(Campaign.id)).where(Campaign.status == status)
			return int(session.scalar(statement) or 0)

	def counts_by_status(self) -> dict[CampaignStatus, int]:
		"""Return campaign counts grouped by status in a single query."""
		statement = (
			select(Campaign.status, func.count(Campaign.id))
			.group_by(Campaign.status)
		)
		with self._session_factory() as session:
			return dict(session.execute(statement).all())

	def count_by_template(self, template_id: int) -> int:
		with self._session_factory() as session:
			statement = select(func.count(Campaign.id)).where(Campaign.template_id == template_id)
			return int(session.scalar(statement) or 0)

	def get_running_campaigns(self) -> list[Campaign]:
		with self._session_factory() as session:
			statement = (
				select(Campaign)
				.options(selectinload(Campaign.template))
				.where(Campaign.status == CampaignStatus.RUNNING)
			)
			return list(session.scalars(statement).all())
