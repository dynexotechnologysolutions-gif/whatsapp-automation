from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.schema import Base

if TYPE_CHECKING:
	from app.models.campaign import Campaign
	from app.models.message_job import MessageJob


def utcnow() -> datetime:
	return datetime.now(timezone.utc)


class Contact(Base):
	__tablename__ = "contacts"

	id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
	campaign_id: Mapped[int] = mapped_column(
		ForeignKey("campaigns.id", ondelete="CASCADE"),
		nullable=False,
		index=True,
	)
	business_name: Mapped[str] = mapped_column(String(255), nullable=False)
	owner_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
	phone: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
	city: Mapped[str | None] = mapped_column(String(255), nullable=True)
	website: Mapped[str | None] = mapped_column(String(255), nullable=True)
	instagram: Mapped[str | None] = mapped_column(String(255), nullable=True)
	email: Mapped[str | None] = mapped_column(String(255), nullable=True)
	notes: Mapped[str | None] = mapped_column(Text, nullable=True)
	extra_data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

	campaign: Mapped[Campaign] = relationship(back_populates="contacts")
	message_jobs: Mapped[list[MessageJob]] = relationship(back_populates="contact")
