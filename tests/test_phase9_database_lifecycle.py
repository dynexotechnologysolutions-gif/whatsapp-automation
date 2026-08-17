from __future__ import annotations

import sqlite3

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.database import connection as connection_module
from app.database.connection import get_session_factory, initialize_database
from app.messaging.whatsapp_web_connector import WhatsAppWebConnector
from app.models import CampaignStatus, MessageStatus
from app.models.campaign import Campaign
from app.models.message_job import MessageJob
from app.models.template import Template
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.contact_repository import ContactRepository
from app.repositories.message_repository import MessageRepository
from app.repositories.template_repository import TemplateRepository
from app.services.campaign_service import CampaignService
from app.services.csv_service import CSVService
from app.services.template_service import TemplateService
from tests.fakes import FakeBrowserTransport, FakeTransportFactory

_TABLES = {"campaigns", "contacts", "message_jobs", "templates"}


def _url(tmp_path) -> str:
	return f"sqlite:///{(tmp_path / 'app.db').as_posix()}"


def _db_path(tmp_path) -> str:
	return str(tmp_path / "app.db")


def _raw_connection(db_path: str) -> sqlite3.Connection:
	connection = sqlite3.connect(db_path)
	connection.row_factory = sqlite3.Row
	return connection


def _full_service(session_factory) -> CampaignService:
	return CampaignService(
		campaign_repository=CampaignRepository(session_factory),
		contact_repository=ContactRepository(session_factory),
		template_repository=TemplateRepository(session_factory),
		message_repository=MessageRepository(session_factory),
		csv_service=CSVService(ContactRepository(session_factory)),
		template_service=TemplateService(
			TemplateRepository(session_factory),
			message_repository=MessageRepository(session_factory),
			campaign_repository=CampaignRepository(session_factory),
		),
	)


def test_initialize_database_is_idempotent_and_creates_tables(tmp_path):
	database_url = _url(tmp_path)
	initialize_database(database_url)
	initialize_database(database_url)  # restart / repeated boot must not fail

	with _raw_connection(_db_path(tmp_path)) as connection:
		rows = connection.execute(
			"SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
		).fetchall()
		tables = {row["name"] for row in rows}
	assert _TABLES <= tables


def test_schema_defines_expected_indexes(tmp_path):
	database_url = _url(tmp_path)
	initialize_database(database_url)

	with _raw_connection(_db_path(tmp_path)) as connection:
		index_names = {
			row["name"]
			for row in connection.execute(
				"SELECT name FROM sqlite_master WHERE type='index'"
			).fetchall()
		}
	assert "ix_message_jobs_status" in index_names
	assert "ix_message_jobs_campaign_id" in index_names
	assert "ix_message_jobs_contact_id" in index_names
	assert "ix_contacts_phone" in index_names
	assert "ix_contacts_campaign_id" in index_names
	assert "ix_campaigns_template_id" in index_names
	assert "sqlite_autoindex_campaigns_1" in index_names  # unique campaign name
	assert "sqlite_autoindex_templates_1" in index_names  # unique template name


def test_sqlite_foreign_keys_are_enforced_on_app_connections(tmp_path):
	database_url = _url(tmp_path)
	initialize_database(database_url)
	session_factory = get_session_factory(database_url)

	campaign = CampaignRepository(session_factory).create(
		Campaign(name="FK anchor", status=CampaignStatus.DRAFT)
	)

	with pytest.raises(IntegrityError):
		with session_factory() as session:
			session.add(
				MessageJob(
					campaign_id=campaign.id,
					contact_id=999_999,  # no such contact -> FK violation
					template_id=999_999,
					phone="+10000000000",
					message="x",
				)
			)
			session.commit()


def test_data_persists_across_engine_recreation(tmp_path):
	database_url = _url(tmp_path)
	initialize_database(database_url)
	session_factory = get_session_factory(database_url)
	template = TemplateRepository(session_factory).create(
		Template(name="Persist", content="Hi {{business_name}}")
	)
	campaign = CampaignRepository(session_factory).create(
		Campaign(name="Persist", status=CampaignStatus.READY, template_id=template.id)
	)

	# True restart simulation: reopen the SAME file with a brand-new engine and
	# sessionmaker, completely independent of the app's engine cache.
	restart_engine = create_engine(database_url)
	with restart_engine.connect() as connection:
		count = connection.execute(text("SELECT COUNT(*) FROM campaigns")).scalar_one()
		assert count == 1

	restart_factory = get_session_factory(database_url)  # cached path still reads disk
	with restart_factory() as session:
		fetched = session.get(Campaign, campaign.id)
		assert fetched is not None
		assert fetched.name == "Persist"
		assert fetched.status == CampaignStatus.READY
		assert fetched.template.name == "Persist"


def test_restart_preserves_completed_campaign_and_sent_jobs(tmp_path):
	database_url = _url(tmp_path)
	initialize_database(database_url)
	session_factory = get_session_factory(database_url)
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	connector = WhatsAppWebConnector(
		FakeTransportFactory(transport),
		session_dir=str(tmp_path / "sessions"),
		command_timeout_s=10.0,
	)
	service = _full_service(session_factory)
	try:
		campaign = service.create_campaign("Restart")
		csv_path = tmp_path / "contacts.csv"
		csv_path.write_text("business_name,phone\nAcme,9876543210\n", encoding="utf-8")
		service.import_contacts(campaign.id, csv_path)
		template = service._template_service.create_template("Restart Template", "Hi {{business_name}}")
		service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)
		service.start_campaign(campaign.id, wait=True)
	finally:
		connector.shutdown(timeout_s=5.0)

	# After the "process" exits, the file must hold the full terminal state.
	with _raw_connection(_db_path(tmp_path)) as connection:
		status = connection.execute(
			"SELECT status, completed_at FROM campaigns WHERE name='Restart'"
		).fetchone()
		assert status["status"] == CampaignStatus.COMPLETED.value
		assert status["completed_at"] is not None
		job = connection.execute(
			"SELECT status, message, sent_at FROM message_jobs"
		).fetchone()
		assert job["status"] == MessageStatus.SENT.value
		assert job["message"] == "Hi Acme"
		assert job["sent_at"] is not None

	# A fresh app boot on the same file sees the identical state.
	initialize_database(database_url)
	restarted_service = _full_service(get_session_factory(database_url))
	restarted = restarted_service.get_campaign_by_name("Restart")
	assert restarted is not None
	assert restarted.status == CampaignStatus.COMPLETED
	assert restarted.completed_at is not None
	stats = restarted_service.get_campaign_stats(restarted.id)
	assert stats is not None and stats.progress_fraction == 1.0
	assert {job.status for job in restarted_service.list_campaign_jobs(restarted.id)} == {
		MessageStatus.SENT
	}


def test_campaign_lifecycle_never_touches_whatsapp_session_directory(tmp_path):
	initialize_database(_url(tmp_path))
	session_dir = tmp_path / "sessions"
	session_dir.mkdir()
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	connector = WhatsAppWebConnector(
		FakeTransportFactory(transport),
		session_dir=str(session_dir),
		command_timeout_s=10.0,
	)
	service = _full_service(get_session_factory(_url(tmp_path)))
	try:
		campaign = service.create_campaign("Isolated")
		csv_path = tmp_path / "contacts.csv"
		csv_path.write_text("business_name,phone\nAcme,9876543210\n", encoding="utf-8")
		service.import_contacts(campaign.id, csv_path)
		template = service._template_service.create_template("T", "Hi {{business_name}}")
		service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)
		service.start_campaign(campaign.id, wait=True)
	finally:
		connector.shutdown(timeout_s=5.0)

	# Database-driven lifecycle work must not create or modify session state.
	assert list(session_dir.iterdir()) == []


def test_engine_caches_stay_bounded_across_many_databases(tmp_path):
	try:
		for index in range(12):
			initialize_database(f"sqlite:///{(tmp_path / f'extra_{index}.db').as_posix()}")
		engine_info = connection_module._engine_cache.cache_info()
		factory_info = connection_module._session_factory_cache.cache_info()
		assert engine_info.maxsize <= 8  # bounded: no engine leak per rerun
		assert engine_info.currsize <= engine_info.maxsize
		assert factory_info.currsize <= factory_info.maxsize
	finally:
		# Restore pristine caches so other suites are unaffected.
		connection_module._engine_cache.cache_clear()
		connection_module._session_factory_cache.cache_clear()
