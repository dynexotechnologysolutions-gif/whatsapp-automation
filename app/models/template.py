from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.schema import Base

if TYPE_CHECKING:
	from app.models.campaign import Campaign
	from app.models.message_job import MessageJob


def utcnow() -> datetime:
	return datetime.now(timezone.utc)


class Template(Base):
	__tablename__ = "templates"

	id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
	name: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
	description: Mapped[str | None] = mapped_column(Text, nullable=True)
	content: Mapped[str] = mapped_column(Text, nullable=False)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
	updated_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		nullable=False,
		default=utcnow,
		onupdate=utcnow,
	)

	message_jobs: Mapped[list[MessageJob]] = relationship(back_populates="template")
	campaigns: Mapped[list[Campaign]] = relationship(back_populates="template")
