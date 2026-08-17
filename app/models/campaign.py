from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Enum as SAEnum, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.schema import Base
from app.models import CampaignStatus

if TYPE_CHECKING:
	from app.models.contact import Contact
	from app.models.message_job import MessageJob
	from app.models.template import Template


def utcnow() -> datetime:
	return datetime.now(timezone.utc)


class Campaign(Base):
	__tablename__ = "campaigns"

	id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
	name: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
	category: Mapped[str | None] = mapped_column(String(100), nullable=True)
	description: Mapped[str | None] = mapped_column(Text, nullable=True)
	status: Mapped[CampaignStatus] = mapped_column(
		SAEnum(CampaignStatus, name="campaign_status", native_enum=False),
		nullable=False,
		default=CampaignStatus.DRAFT,
	)
	template_id: Mapped[int | None] = mapped_column(
		ForeignKey("templates.id", ondelete="SET NULL"),
		nullable=True,
		index=True,
	)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
	updated_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		nullable=False,
		default=utcnow,
		onupdate=utcnow,
	)
	started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

	contacts: Mapped[list[Contact]] = relationship(
		back_populates="campaign",
		cascade="all, delete-orphan",
	)
	message_jobs: Mapped[list[MessageJob]] = relationship(
		back_populates="campaign",
		cascade="all, delete-orphan",
	)
	template: Mapped[Template | None] = relationship(back_populates="campaigns")
