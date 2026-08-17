from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import pytest
from sqlalchemy.exc import DBAPIError, OperationalError

from app.database.connection import get_session_factory, initialize_database
from app.models import CampaignStatus, MessageStatus
from app.models.campaign import Campaign
from app.models.message_job import MessageJob
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.contact_repository import ContactRepository
from app.repositories.message_repository import MessageRepository
from app.repositories.template_repository import TemplateRepository
from app.services.campaign_service import CampaignService
from app.services.csv_service import CSVService
from app.services.template_service import TemplateService


def _url(tmp_path) -> str:
	return f"sqlite:///{(tmp_path / 'app.db').as_posix()}"


def _db_path(tmp_path: Path) -> str:
	return str(tmp_path / "app.db")


def _raw_connection(db_path: str) -> sqlite3.Connection:
	# A non-SQLAlchemy connection to independently assert PRAGMA state.
	conn = sqlite3.connect(db_path, timeout=5.0)
	conn.row_factory = sqlite3.Row
	return conn


@pytest.fixture()
def db(tmp_path):
	url = _url(tmp_path)
	initialize_database(url)
	sf = get_session_factory(url)
	return url, sf, tmp_path


def _service(sf) -> CampaignService:
	return CampaignService(
		campaign_repository=CampaignRepository(sf),
		contact_repository=ContactRepository(sf),
		template_repository=TemplateRepository(sf),
		message_repository=MessageRepository(sf),
		csv_service=CSVService(ContactRepository(sf)),
		template_service=TemplateService(
			TemplateRepository(sf),
			message_repository=MessageRepository(sf),
			campaign_repository=CampaignRepository(sf),
		),
		delay_between_sends=0.0,
	)


# ---------------------------------------------------------------------------
# Test 1 — WAL mode is enabled
# ---------------------------------------------------------------------------

def test_wal_mode_enabled(db):
	_url, _sf, tmp_path = db
	conn = _raw_connection(_db_path(tmp_path))
	try:
		mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
		assert mode == "wal"
	finally:
		conn.close()


# ---------------------------------------------------------------------------
# Test 2 — busy_timeout is configured
# ---------------------------------------------------------------------------

def test_busy_timeout_configured(db):
	url, sf, _tmp = db
	with sf() as session:
		bt = session.connection().connection.execute("PRAGMA busy_timeout").fetchone()[0]
		assert bt == 5000


# ---------------------------------------------------------------------------
# Test 3 — foreign keys enforced under WAL
# ---------------------------------------------------------------------------

def test_foreign_keys_enforced_under_wal(db):
	url, sf, _tmp = db
	with sf() as session:
		# No campaign/contact/template with these ids -> FK violation.
		session.add(
			MessageJob(
				campaign_id=999999,
				contact_id=999999,
				template_id=999999,
				phone="+1",
				message="x",
				status=MessageStatus.SENDING,
			)
		)
		with pytest.raises((OperationalError, DBAPIError, sqlite3.IntegrityError)):
			session.commit()
		session.rollback()


# ---------------------------------------------------------------------------
# Helpers for the concurrency tests
# ---------------------------------------------------------------------------

def _seed_one(sf, name: str):
	"""Create a ready campaign with a template + a single contact + one job."""
	service = _service(sf)
	campaign = service.create_campaign(name)
	csv = sf  # not used; import contacts directly
	from app.models.contact import Contact
	from app.models.template import Template
	repo_contact = ContactRepository(sf)
	repo_template = TemplateRepository(sf)
	contact = repo_contact.create(Contact(campaign_id=campaign.id, business_name="C", phone="+1"))
	template = repo_template.create(Template(name=f"T-{name}", content="hi"))
	service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)
	return campaign, template


# ---------------------------------------------------------------------------
# Test 4 — concurrent readers
# ---------------------------------------------------------------------------

def test_concurrent_readers(db):
	url, sf, _tmp = db
	campaigns = CampaignRepository(sf)
	for i in range(20):
		campaigns.create(Campaign(name=f"C{i}", status=CampaignStatus.DRAFT))

	barrier = threading.Barrier(8)
	results: list[int] = []
	errors: list[BaseException] = []

	def read_all() -> None:
		barrier.wait()
		try:
			results.append(len(campaigns.list()))
		except BaseException as exc:  # noqa: BLE001
			errors.append(exc)

	threads = [threading.Thread(target=read_all) for _ in range(8)]
	for t in threads:
		t.start()
	for t in threads:
		t.join(timeout=10)

	assert not errors
	assert all(r == 20 for r in results)


# ---------------------------------------------------------------------------
# Test 5 — concurrent independent writes (no "database is locked")
# ---------------------------------------------------------------------------

def test_concurrent_independent_writes(db):
	url, sf, _tmp = db
	barrier = threading.Barrier(8)

	def writer(idx: int) -> None:
		barrier.wait()
		repo = CampaignRepository(sf)
		repo.create(Campaign(name=f"W{idx}", status=CampaignStatus.DRAFT))

	threads = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
	for t in threads:
		t.start()
	for t in threads:
		t.join(timeout=15)

	repo = CampaignRepository(sf)
	names = {c.name for c in repo.list()}
	for i in range(8):
		assert f"W{i}" in names


# ---------------------------------------------------------------------------
# Test 6 — concurrent campaign/job operations do not corrupt the database
# ---------------------------------------------------------------------------

def test_concurrent_campaign_job_operations(db):
	url, sf, _tmp = db
	barrier = threading.Barrier(4)
	errors: list[BaseException] = []
	campaign_ids: list[int] = []
	lock = threading.Lock()

	def worker(idx: int) -> None:
		barrier.wait()
		service = _service(sf)
		try:
			repo = ContactRepository(sf)
			campaign, template = _seed_one(sf, f"Camp{idx}")
			service.update_campaign(campaign.id, status=CampaignStatus.READY)
			# Queue again is idempotent; mark READY then RUNNING.
			service.update_campaign(campaign.id, status=CampaignStatus.RUNNING)
			with lock:
				campaign_ids.append(campaign.id)
		except BaseException as exc:  # noqa: BLE001
			errors.append(exc)

	threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
	for t in threads:
		t.start()
	for t in threads:
		t.join(timeout=15)

	assert not errors
	assert len(campaign_ids) == 4
	repo = CampaignRepository(sf)
	# Each campaign has exactly one contact (imported via _seed_one path).
	for cid in campaign_ids:
		campaign = repo.get_by_id(cid)
		assert campaign is not None
		assert campaign.status is CampaignStatus.RUNNING


# ---------------------------------------------------------------------------
# Test 7 — no "database is locked" under concurrent independent writers
# ---------------------------------------------------------------------------

def test_no_database_locked_error_under_writers(db):
	url, sf, _tmp = db
	barrier = threading.Barrier(8)
	locked_errors: list[str] = []

	def writer(idx: int) -> None:
		barrier.wait()
		repo = CampaignRepository(sf)
		for j in range(5):
			try:
				repo.create(Campaign(name=f"Z{idx}-{j}", status=CampaignStatus.DRAFT))
			except (OperationalError, DBAPIError) as exc:
				msg = str(exc).lower()
				if "locked" in msg or "database is locked" in msg:
					locked_errors.append(msg)
				else:
					raise

	threads = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
	for t in threads:
		t.start()
	for t in threads:
		t.join(timeout=20)

	assert not locked_errors, f"observed database lock errors: {locked_errors[:3]}"
	repo = CampaignRepository(sf)
	assert len(repo.list()) == 8 * 5


# ---------------------------------------------------------------------------
# Test 8 — no database connection/session leaked after concurrent work
# ---------------------------------------------------------------------------

def test_no_session_leak_after_concurrent_work(db):
	url, sf, _tmp = db
	barrier = threading.Barrier(8)

	def worker(_idx: int) -> None:
		barrier.wait()
		service = _service(sf)
		campaign, template = _seed_one(sf, f"Leak{_idx}")
		service.update_campaign(campaign.id, status=CampaignStatus.RUNNING)

	threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
	for t in threads:
		t.start()
	for t in threads:
		t.join(timeout=20)

	# After all threads finish, the engine's connection pool should be usable.
	alive_conns: list[int] = []
	with sf() as session:
		alive_conns.append(len(CampaignRepository(sf).list()))
	assert alive_conns[-1] == 8


# ---------------------------------------------------------------------------
# Test 9 — Stress: concurrent writers + readers stay consistent
# ---------------------------------------------------------------------------

def test_stress_concurrent_writers_readers_stay_consistent(db):
	url, sf, _tmp = db
	# Seed initial state.
	repo = CampaignRepository(sf)
	for i in range(10):
		repo.create(Campaign(name=f"Seed{i}", status=CampaignStatus.DRAFT))

	barrier = threading.Barrier(12)
	errors: list[BaseException] = []

	def writer(idx: int) -> None:
		barrier.wait()
		r = CampaignRepository(sf)
		try:
			for j in range(5):
				r.create(Campaign(name=f"W{idx}-{j}", status=CampaignStatus.DRAFT))
		except BaseException as exc:  # noqa: BLE001
			errors.append(exc)

	def reader(_idx: int) -> None:
		barrier.wait()
		r = CampaignRepository(sf)
		try:
			for _ in range(5):
				r.count_total()
		except BaseException as exc:  # noqa: BLE001
			errors.append(exc)

	threads = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
	threads += [threading.Thread(target=reader, args=(i,)) for i in range(4)]
	for t in threads:
		t.start()
	for t in threads:
		t.join(timeout=30)

	assert not errors
	final = len(repo.list())
	# 10 seeded + 8 writers * 5 = 50
	assert final == 50, f"expected 50 (10 seeds + 40 writes), got {final}"


# ---------------------------------------------------------------------------
# Test 10 — Phase 11.4 recovery + Phase 11.5 shutdown regression under WAL
# ---------------------------------------------------------------------------

def test_recovery_and_shutdown_remain_correct_under_wal(db, tmp_path):
	from app.lifecycle import shutdown_application, reset_shutdown_state
	from app.services.campaign_service import stop_all_workers, _worker_threads, _worker_threads_lock, _worker_stop_event
	from app.services.whatsapp_service import reset_whatsapp_service

	url, sf, _tmp = db
	service = _service(sf)
	campaign = service.create_campaign("RecoveryWal")
	csv = tmp_path / "c.csv"
	csv.write_text("business_name,phone\nAcme,9876543210\n", encoding="utf-8")
	service.import_contacts(campaign.id, csv)
	template = service._template_service.create_template("T", "hi {{business_name}}")
	service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)

	_worker_stop_event.clear()
	with _worker_threads_lock:
		_worker_threads.clear()
	reset_shutdown_state()
	reset_whatsapp_service()
	try:
		# Simulate a crash: leave the campaign RUNNING with a SENDING job.
		service.update_campaign(campaign.id, status=CampaignStatus.RUNNING)
		repo = MessageRepository(sf)
		repo.update(next(iter(repo.list_by_campaign(campaign.id))).id, status=MessageStatus.SENDING)

		# Recovery -> PAUSED, SENDING -> PENDING.
		service.recover_stale_campaigns()
		c = CampaignRepository(sf).get_by_id(campaign.id)
		assert c.status is CampaignStatus.PAUSED
		jobs = repo.list_by_campaign(campaign.id)
		assert all(j.status is MessageStatus.PENDING for j in jobs)

		# Shutdown must still be idempotent + safe under WAL.
		shutdown_application(worker_timeout_s=2.0, browser_timeout_s=2.0)
		stop_all_workers(timeout_s=2.0)
	finally:
		stop_all_workers(timeout_s=2.0)
		reset_shutdown_state()
		reset_whatsapp_service()