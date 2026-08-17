from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Enum as SAEnum, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.schema import Base
from app.models import MessageStatus

if TYPE_CHECKING:
	from app.models.campaign import Campaign
	from app.models.contact import Contact
	from app.models.template import Template


def utcnow() -> datetime:
	return datetime.now(timezone.utc)


class MessageJob(Base):
	__tablename__ = "message_jobs"
	__table_args__ = (
		UniqueConstraint("campaign_id", "contact_id", name="uq_message_jobs_campaign_contact"),
	)

	id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
	campaign_id: Mapped[int] = mapped_column(
		ForeignKey("campaigns.id", ondelete="CASCADE"),
		nullable=False,
		index=True,
	)
	contact_id: Mapped[int] = mapped_column(
		ForeignKey("contacts.id", ondelete="CASCADE"),
		nullable=False,
		index=True,
	)
	template_id: Mapped[int] = mapped_column(
		ForeignKey("templates.id", ondelete="RESTRICT"),
		nullable=False,
	)
	phone: Mapped[str] = mapped_column(String(32), nullable=False)
	message: Mapped[str] = mapped_column(Text, nullable=False)
	status: Mapped[MessageStatus] = mapped_column(
		SAEnum(MessageStatus, name="message_status", native_enum=False),
		nullable=False,
		default=MessageStatus.PENDING,
		index=True,
	)
	attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
	error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
	updated_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		nullable=False,
		default=utcnow,
		onupdate=utcnow,
	)
	sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

	campaign: Mapped[Campaign] = relationship(back_populates="message_jobs")
	contact: Mapped[Contact] = relationship(back_populates="message_jobs")
	template: Mapped[Template] = relationship(back_populates="message_jobs")
