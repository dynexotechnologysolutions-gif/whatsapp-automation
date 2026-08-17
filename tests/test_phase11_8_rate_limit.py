from __future__ import annotations

import threading
import time as _realtime
import types
from pathlib import Path

import pytest

from app.config import AppSettings, load_settings
from app.database.connection import get_session_factory, initialize_database
from app.messaging.base import DeliveryState, SendResult
from app.messaging.mock_connector import MockConnector, SendRecord
from app.models import CampaignStatus, MessageStatus
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.contact_repository import ContactRepository
from app.repositories.message_repository import MessageRepository
from app.repositories.template_repository import TemplateRepository
from app.services.campaign_service import CampaignService
from app.services.csv_service import CSVService
from app.services.template_service import TemplateService
from app.worker import campaign_worker as worker_module
from app.worker.campaign_worker import CampaignWorker


def _url(tmp_path) -> str:
	return f"sqlite:///{(tmp_path / 'app.db').as_posix()}"


@pytest.fixture()
def db(tmp_path):
	url = _url(tmp_path)
	initialize_database(url)
	sf = get_session_factory(url)
	return sf, tmp_path


def _service(sf) -> CampaignService:
	return CampaignService(
		campaign_repository=CampaignRepository(sf),
		contact_repository=ContactRepository(sf),
		template_repository=TemplateRepository(sf),
		message_repository=MessageRepository(sf),
		csv_service=CSVService(ContactRepository(sf)),
		template_service=TemplateService(TemplateRepository(sf)),
	)


def _build_queued(db, name: str, phones: list[str]):
	sf, tmp_path = db
	service = _service(sf)
	campaign = service.create_campaign(name)
	csv = tmp_path / f"{name}.csv"
	csv.write_text(
		"business_name,phone\n" + "\n".join(f"C{i},{p}" for i, p in enumerate(phones)),
		encoding="utf-8",
	)
	service.import_contacts(campaign.id, csv)
	template = service._template_service.create_template(f"T {name}", "hi {{business_name}}")
	service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)
	return campaign, service


def _make_worker(sf, connector, *, stop_event=None, rate_limit_enabled=False, min_interval=0.0):
	return CampaignWorker(
		connector=connector,
		message_repository=MessageRepository(sf),
		campaign_repository=CampaignRepository(sf),
		stop_event=stop_event,
		rate_limit_enabled=rate_limit_enabled,
		min_send_interval_seconds=min_interval,
	)


# --- Fake clock / stop-event seams (deterministic, no real sleeps) ----------


class _FakeClock:
	def __init__(self) -> None:
		self.now = 0.0
		self.waits: list[tuple[str, float]] = []

	def monotonic(self) -> float:
		return self.now

	def sleep(self, seconds: float) -> None:
		self.waits.append(("sleep", seconds))
		self.now += seconds


class _FakeStopEvent:
	"""threading.Event seam: wait(timeout) advances the fake clock by timeout."""

	def __init__(self, clock: _FakeClock) -> None:
		self._clock = clock
		self._set = False
		self.wait_calls = 0
		self.after_polls: int | None = None
		self.on_poll = None

	def is_set(self) -> bool:
		return self._set

	def set(self) -> None:
		self._set = True

	def wait(self, timeout: float) -> bool:
		self.wait_calls += 1
		self._clock.waits.append(("wait", timeout))
		if self.on_poll is not None:
			self.on_poll(self.wait_calls)
		if self.after_polls is not None and self.wait_calls >= self.after_polls:
			self._set = True
		if self._set:
			return True
		self._clock.now += timeout
		return False


@pytest.fixture()
def fake_time(monkeypatch):
	clock = _FakeClock()
	monkeypatch.setattr(
		worker_module,
		"time",
		types.SimpleNamespace(monotonic=clock.monotonic, sleep=clock.sleep),
	)
	return clock


# --- Configuration ----------------------------------------------------------


def test_rate_limit_disabled_by_default():
	settings = AppSettings()
	assert settings.rate_limit_enabled is False
	assert load_settings().rate_limit_enabled is False


def test_rate_limit_can_be_enabled(monkeypatch):
	monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
	assert load_settings().rate_limit_enabled is True


def test_valid_interval_accepted(monkeypatch):
	monkeypatch.setenv("WHATSAPP_MIN_SEND_INTERVAL_SECONDS", "7.5")
	assert load_settings().whatsapp_min_send_interval_seconds == 7.5


def test_invalid_interval_uses_safe_default(monkeypatch):
	monkeypatch.setenv("WHATSAPP_MIN_SEND_INTERVAL_SECONDS", "not-a-number")
	# Non-numeric env -> existing _float_env falls back to the configured default.
	assert load_settings().whatsapp_min_send_interval_seconds == 5.0


def test_negative_interval_clamps_to_no_pacing(db, fake_time):
	sf, _tmp = db
	campaign, _ = _build_queued(db, "Neg", ["+919876543210", "+919876543211"])
	clock = fake_time
	stop = _FakeStopEvent(clock)
	worker = _make_worker(sf, MockConnector(), stop_event=stop, rate_limit_enabled=True, min_interval=-5.0)
	run = worker.process_pending_jobs(campaign.id)
	assert run.sent == 2
	assert clock.waits == []  # clamped interval <= 0 -> no pacing wait


# --- Worker pacing ----------------------------------------------------------


def test_disabled_mode_adds_no_pacing(db, fake_time):
	sf, _tmp = db
	campaign, _ = _build_queued(db, "Dis", ["+919876543210", "+919876543211"])
	clock = fake_time
	worker = _make_worker(sf, MockConnector(), rate_limit_enabled=False, min_interval=30.0)
	run = worker.process_pending_jobs(campaign.id)
	assert run.sent == 2
	assert clock.waits == []  # disabled -> zero pacing, even with an interval set


def test_enabled_mode_enforces_min_interval(db, fake_time):
	sf, _tmp = db
	campaign, _ = _build_queued(db, "Enf", ["+919876543210", "+919876543211"])
	clock = fake_time
	stop = _FakeStopEvent(clock)
	worker = _make_worker(sf, MockConnector(), stop_event=stop, rate_limit_enabled=True, min_interval=5.0)
	run = worker.process_pending_jobs(campaign.id)
	assert run.sent == 2
	total_wait = sum(d for tag, d in clock.waits if tag == "wait")
	assert total_wait == 5.0  # exactly one pacing period between the two attempts
	assert clock.now == 5.0


def test_first_send_does_not_wait(db, fake_time):
	sf, _tmp = db
	campaign, _ = _build_queued(db, "First", ["+919876543210"])
	clock = fake_time
	stop = _FakeStopEvent(clock)
	worker = _make_worker(sf, MockConnector(), stop_event=stop, rate_limit_enabled=True, min_interval=5.0)
	run = worker.process_pending_jobs(campaign.id)
	assert run.sent == 1
	assert clock.waits == []
	assert clock.now == 0.0


def test_rate_limiter_uses_monotonic_time(db, fake_time):
	sf, _tmp = db
	campaign, _ = _build_queued(db, "Mono", ["+919876543210", "+919876543211"])
	clock = fake_time
	clock.now = 2.0  # arbitrary monotonic origin
	stop = _FakeStopEvent(clock)
	worker = _make_worker(sf, MockConnector(), stop_event=stop, rate_limit_enabled=True, min_interval=5.0)
	run = worker.process_pending_jobs(campaign.id)
	assert run.sent == 2
	# Pacing is relative to the monotonic clock, not wall time.
	assert clock.now == 2.0 + 5.0


# --- Pause / stop / shutdown interruption -----------------------------------


def test_stop_interrupts_pacing_wait(db, fake_time):
	sf, _tmp = db
	campaign, _ = _build_queued(db, "Stop", ["+919876543210", "+919876543211", "+919876543212"])
	clock = fake_time
	stop = _FakeStopEvent(clock)
	stop.after_polls = 2  # stop arrives during the second pacing poll
	worker = _make_worker(sf, MockConnector(), stop_event=stop, rate_limit_enabled=True, min_interval=30.0)
	run = worker.process_pending_jobs(campaign.id)
	assert run.sent == 1
	assert run.skipped == 2
	assert run.campaign_status is CampaignStatus.RUNNING
	# Interrupted on the second poll: only the first 0.2s slice elapsed.
	assert clock.now == 0.2


def test_pause_interrupts_pacing_wait(db, fake_time):
	sf, tmp_path = db
	campaign, service = _build_queued(db, "Pause", ["+919876543210", "+919876543211", "+919876543212"])
	clock = fake_time
	stop = _FakeStopEvent(clock)
	campaign_id = campaign.id

	def pause_on_first_poll(call: int) -> None:
		if call == 1:
			service.update_campaign(campaign_id, status=CampaignStatus.PAUSED)

	stop.on_poll = pause_on_first_poll
	worker = _make_worker(sf, MockConnector(), stop_event=stop, rate_limit_enabled=True, min_interval=30.0)
	run = worker.process_pending_jobs(campaign.id)
	assert run.sent == 1
	assert run.skipped == 2
	assert clock.now == 0.2  # paused after the first 0.2s poll slice


def test_shutdown_signal_interrupts_pacing_wait(db):
	sf, tmp_path = db
	campaign, _ = _build_queued(db, "Shut", ["+919876543210", "+919876543211", "+919876543212"])
	connector = MockConnector()
	stop = threading.Event()
	worker = _make_worker(sf, connector, stop_event=stop, rate_limit_enabled=True, min_interval=60.0)
	result: dict = {}

	def run() -> None:
		result["run"] = worker.process_pending_jobs(campaign.id)

	thread = threading.Thread(target=run)
	thread.start()
	# Wait until the first send happened (the worker is now pacing toward job 2).
	deadline = _realtime.monotonic() + 5.0
	while _realtime.monotonic() < deadline and len(connector.calls) < 1:
		_realtime.sleep(0.01)
	stop.set()  # graceful shutdown signal
	thread.join(timeout=5.0)
	assert not thread.is_alive()
	r = result["run"]
	assert r.sent == 1
	assert r.skipped == 2


# --- DeliveryState compatibility --------------------------------------------


class _UnknownConnector(MockConnector):
	def send_message(self, phone_number: str, message: str):
		self.calls.append(SendRecord(phone_number=phone_number, message=message, success=False))
		return SendResult(success=False, error="send timed out", delivery_state=DeliveryState.UNKNOWN)


def test_confirmed_remains_confirmed_with_pacing(db, fake_time):
	sf, _tmp = db
	campaign, _ = _build_queued(db, "Conf", ["+919876543210", "+919876543211"])
	clock = fake_time
	stop = _FakeStopEvent(clock)
	connector = MockConnector()
	worker = _make_worker(sf, connector, stop_event=stop, rate_limit_enabled=True, min_interval=5.0)
	run = worker.process_pending_jobs(campaign.id)
	assert run.sent == 2
	# MockConnector success reports DeliveryState.CONFIRMED -> SENT (unchanged).
	jobs = {j.phone: j for j in MessageRepository(sf).list_by_campaign(campaign.id)}
	assert all(j.status is MessageStatus.SENT for j in jobs.values())


def test_failed_remains_failed(db):
	sf, _tmp = db
	campaign, _ = _build_queued(db, "Fail", ["+919876543210"])
	connector = MockConnector(fail_all=True)  # FAILED delivery_state
	worker = _make_worker(sf, connector, rate_limit_enabled=True, min_interval=5.0)
	run = worker.process_pending_jobs(campaign.id)
	assert run.sent == 0
	assert run.failed == 1
	job = MessageRepository(sf).list_by_campaign(campaign.id)[0]
	assert job.status is MessageStatus.FAILED
	assert "Simulated failure" in (job.error_message or "")
	assert job.attempt_count == 1


def test_unknown_remains_unknown_and_non_retryable(db):
	sf, _tmp = db
	campaign, _ = _build_queued(db, "Unk", ["+919876543210"])
	connector = _UnknownConnector()
	worker = _make_worker(sf, connector, rate_limit_enabled=True, min_interval=5.0)
	run = worker.process_pending_jobs(campaign.id)
	assert run.sent == 0
	assert run.failed == 1
	job = MessageRepository(sf).list_by_campaign(campaign.id)[0]
	# UNKNOWN -> persisted as FAILED with the AMBIGUOUS marker (existing behavior).
	assert job.status is MessageStatus.FAILED
	assert job.error_message and job.error_message.startswith("AMBIGUOUS:")
	assert job.attempt_count == 1
	# The connector was called exactly once for this phone (never auto-retried).
	assert len(connector.calls) == 1


# --- Duplicate-send safety --------------------------------------------------


def test_no_duplicate_send_with_pacing(db, fake_time):
	sf, _tmp = db
	campaign, _ = _build_queued(db, "NoDup", ["+919876543210"])
	clock = fake_time
	stop = _FakeStopEvent(clock)
	connector = MockConnector()
	worker = _make_worker(sf, connector, stop_event=stop, rate_limit_enabled=True, min_interval=5.0)
	# Run twice: pacing must not cause a second send of an already-SENT job.
	first = worker.process_pending_jobs(campaign.id)
	clock.now = 100.0
	second = worker.process_pending_jobs(campaign.id)
	assert first.sent == 1
	assert second.sent == 0
	assert second.processed == 0
	assert len(connector.calls) == 1


# --- CampaignService wiring -------------------------------------------------


def test_campaign_service_wires_rate_limit_settings_to_worker(monkeypatch, tmp_path):
	monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
	monkeypatch.setenv("WHATSAPP_MIN_SEND_INTERVAL_SECONDS", "2.5")
	monkeypatch.setenv("DATABASE_URL", _url(tmp_path))
	service = CampaignService()
	assert service._worker._rate_limit_enabled is True
	assert service._worker._min_send_interval_seconds == 2.5


def test_campaign_service_disabled_by_default(monkeypatch, tmp_path):
	monkeypatch.setenv("DATABASE_URL", _url(tmp_path))
	monkeypatch.delenv("RATE_LIMIT_ENABLED", raising=False)
	service = CampaignService()
	assert service._worker._rate_limit_enabled is False


def test_explicit_rate_limit_params_override_settings(monkeypatch, tmp_path):
	monkeypatch.setenv("RATE_LIMIT_ENABLED", "false")
	monkeypatch.setenv("DATABASE_URL", _url(tmp_path))
	service = CampaignService(rate_limit_enabled=True, min_send_interval_seconds=3.0)
	assert service._worker._rate_limit_enabled is True
	assert service._worker._min_send_interval_seconds == 3.0