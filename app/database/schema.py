from __future__ import annotations

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
	pass


def initialize_schema(engine: Engine) -> None:
	from app.models.campaign import Campaign
	from app.models.contact import Contact
	from app.models.message_job import MessageJob
	from app.models.template import Template

	_ = (Campaign, Contact, MessageJob, Template)
	Base.metadata.create_all(bind=engine)

	if engine.dialect.name != "sqlite":
		return

	inspector = inspect(engine)
	if "campaigns" not in inspector.get_table_names():
		return

	campaign_columns = {column["name"] for column in inspector.get_columns("campaigns")}
	if "template_id" not in campaign_columns:
		with engine.begin() as connection:
			connection.execute(text("ALTER TABLE campaigns ADD COLUMN template_id INTEGER"))
			connection.execute(text("CREATE INDEX IF NOT EXISTS ix_campaigns_template_id ON campaigns (template_id)"))
