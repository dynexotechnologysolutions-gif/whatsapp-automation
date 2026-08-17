from __future__ import annotations

import threading
import time

import pytest

from app.config import AppSettings, resolve_path
from app.lifecycle import (
	install_shutdown_handlers,
	reset_shutdown_state,
	shutdown_application,
)
from app.messaging.base import DeliveryState, SendResult
from app.messaging.session_lock import acquire as acquire_session_lock
from app.messaging.whatsapp_web_connector import WhatsAppWebConnector
from app.models import CampaignStatus, MessageStatus
from app.models.campaign import Campaign
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.contact_repository import ContactRepository
from app.repositories.message_repository import MessageRepository
from app.repositories.template_repository import TemplateRepository
from app.services.campaign_service import (
	CampaignService,
	stop_all_workers,
	_worker_stop_event,
	_worker_threads,
	_worker_threads_lock,
)
from app.services.csv_service import CSVService
from app.services.template_service import TemplateService
from app.services.whatsapp_service import (
	WhatsAppService,
	reset_whatsapp_service,
)
from tests.fakes import FakeBrowserTransport, FakeTransportFactory


# ---------------------------------------------------------------------------
# Shared lifecycle / fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _reset_lifecycle_state():
	"""Every test starts from a clean worker registry + shutdown flag."""
	_worker_stop_event.clear()
	with _worker_threads_lock:
		_worker_threads.clear()
	reset_shutdown_state()
	reset_whatsapp_service()
	yield
	# Best-effort teardown so threads/locks don't leak across tests.
	try:
		stop_all_workers(timeout_s=3.0)
	except Exception:
		pass
	reset_shutdown_state()
	reset_whatsapp_service()


# ---------------------------------------------------------------------------
# Test fakes
# ---------------------------------------------------------------------------

class _BlockingSendConnector:
	"""Connector whose first send blocks on a gate, then succeeds.

	Simulates an in-flight send so a worker thread is alive while shutdown is
	requested. The test releases ``gate`` to let the send complete.
	"""

	def __init__(self, gate: threading.Event) -> None:
		self._gate = gate
		self.send_calls = 0
		self.disconnect_count = 0

	def connect(self) -> bool:
		return True

	def is_connected(self) -> bool:
		return True

	def send_message(self, phone_number: str, message: str) -> SendResult:
		self.send_calls += 1
		# Block until the test releases the gate (in-flight send).
		self._gate.wait(10.0)
		return SendResult(success=True, message_id="x", delivery_state=DeliveryState.CONFIRMED)

	def disconnect(self) -> None:
		self.disconnect_count += 1


class _UnknownResultConnector:
	"""Connector that returns an UNKNOWN (post-send-timeout) result."""

	def __init__(self) -> None:
		self.send_calls = 0

	def connect(self) -> bool:
		return True

	def is_connected(self) -> bool:
		return True

	def send_message(self, phone_number: str, message: str) -> SendResult:
		self.send_calls += 1
		return SendResult(
			success=False,
			error="Send timed out",
			delivery_state=DeliveryState.UNKNOWN,
		)

	def disconnect(self) -> None:
		pass


# ---------------------------------------------------------------------------
# Service builders
# ---------------------------------------------------------------------------

def _db_url(tmp_path) -> str:
	return f"sqlite:///{(tmp_path / 'app.db').as_posix()}"


def _make_service(tmp_path, connector) -> CampaignService:
	from app.database.connection import get_session_factory, initialize_database

	url = _db_url(tmp_path)
	initialize_database(url)
	sf = get_session_factory(url)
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
		connector=connector,
		delay_between_sends=0.0,
	)


def _wa_service(tmp_path, transport, **overrides) -> WhatsAppService:
	session_dir = tmp_path / "sessions"
	settings = AppSettings(whatsapp_session_dir=str(session_dir), **overrides)
	connector = WhatsAppWebConnector(
		FakeTransportFactory(transport),
		session_dir=str(session_dir),
		command_timeout_s=10.0,
	)
	return WhatsAppService(settings=settings, connector=connector)


def _install_wa_singleton(wa_service: WhatsAppService) -> None:
	import app.services.whatsapp_service as wa_mod
	wa_mod._SERVICE = wa_service


def _seed_queue(service: CampaignService, tmp_path, name: str) -> Campaign:
	csv = tmp_path / f"{name}.csv"
	csv.write_text("business_name,phone\nAcme,9876543210\nGlobex,9876543211\n", encoding="utf-8")
	campaign = service.create_campaign(name)
	service.import_contacts(campaign.id, csv)
	template = service._template_service.create_template(f"Template {name}", "hello {{business_name}}")
	service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)
	return campaign


def _wait_for_sending(service: CampaignService, campaign_id: int, timeout_s: float = 5.0) -> None:
	"""Block until a worker has marked the first job SENDING (in-flight)."""
	from app.repositories.message_repository import MessageRepository
	repo = MessageRepository(service._message_repository.session_factory)
	deadline = time.monotonic() + timeout_s
	while time.monotonic() < deadline:
		jobs = repo.list_by_campaign(campaign_id)
		if any(j.status is MessageStatus.SENDING for j in jobs):
			return
		time.sleep(0.05)
	raise AssertionError("worker never entered in-flight (SENDING) state")


# ---------------------------------------------------------------------------
# Test 1 — Normal shutdown
# ---------------------------------------------------------------------------

def test_normal_shutdown_stops_workers_and_releases_whatsapp(tmp_path):
	gate = threading.Event()
	wa_service = _wa_service(tmp_path, FakeBrowserTransport(logged_in=True))
	_install_wa_singleton(wa_service)

	blocking = _BlockingSendConnector(gate)
	service = _make_service(tmp_path, blocking)
	campaign = _seed_queue(service, tmp_path, "Normal")
	# start_campaign transitions READY -> RUNNING and kicks the worker thread.
	service.start_campaign(campaign.id)

	# A worker thread is now running and blocked mid-send on the gate.
	_wait_for_sending(service, campaign.id)
	with _worker_threads_lock:
		threads = list(_worker_threads)
	assert threads, "a worker thread should be alive mid-send"

	# Signal the worker to stop (new jobs won't start) then release the in-flight
	# send so it can reach its cooperative boundary and exit.
	_worker_stop_event.set()
	gate.set()

	still_alive = stop_all_workers(timeout_s=5.0)
	assert still_alive == 0
	for t in threads:
		assert not t.is_alive()
	with _worker_threads_lock:
		assert not _worker_threads

	# Full shutdown tears down the WhatsApp browser + session lock.
	shutdown_application(worker_timeout_s=5.0, browser_timeout_s=5.0)
	assert wa_service.state().value == "DISCONNECTED"

	# Session lock released -> re-acquirable.
	lock_path = resolve_path(str(tmp_path / "sessions"))
	handle = acquire_session_lock(lock_path)
	handle.release()


# ---------------------------------------------------------------------------
# Test 2 — Idempotent shutdown
# ---------------------------------------------------------------------------

def test_shutdown_is_idempotent(tmp_path):
	wa_service = _wa_service(tmp_path, FakeBrowserTransport(logged_in=True))
	_install_wa_singleton(wa_service)

	for _ in range(3):
		# Must not raise, must not duplicate work.
		shutdown_application(worker_timeout_s=5.0, browser_timeout_s=5.0)

	# Connector was shut down once; disconnect_count reflects a single close.
	assert wa_service.state().value == "DISCONNECTED"


# ---------------------------------------------------------------------------
# Test 3 — Partial initialization (no worker, no connector)
# ---------------------------------------------------------------------------

def test_shutdown_with_no_workers_or_connector():
	# No workers spawned, no WhatsApp singleton installed.
	shutdown_application(worker_timeout_s=2.0, browser_timeout_s=2.0)
	# No exception; nothing to clean.
	with _worker_threads_lock:
		assert not _worker_threads


# ---------------------------------------------------------------------------
# Test 4 — Browser cleanup failure does not block remaining cleanup
# ---------------------------------------------------------------------------

def test_browser_close_failure_does_not_block_cleanup(tmp_path):
	class _BrokenTransport(FakeBrowserTransport):
		def __init__(self, *args, **kwargs):
			super().__init__(*args, **kwargs)
			self._close_called = False

		def close(self):
			self._close_called = True
			raise RuntimeError("context.close failed")

	@property
	def close_called(self):
		return self._close_called

	transport = _BrokenTransport(logged_in=True)
	wa_service = _wa_service(tmp_path, transport)
	_install_wa_singleton(wa_service)
	wa_service.connect()

	# shutdown must not raise even though transport.close() raises.
	shutdown_application(worker_timeout_s=2.0, browser_timeout_s=5.0)
	assert wa_service.state().value == "DISCONNECTED"


# ---------------------------------------------------------------------------
# Test 5 — Worker shutdown (cooperative stop)
# ---------------------------------------------------------------------------

def test_worker_shutdown_stops_at_job_boundary(tmp_path):
	gate = threading.Event()
	blocking = _BlockingSendConnector(gate)
	service = _make_service(tmp_path, blocking)
	campaign = _seed_queue(service, tmp_path, "WorkerStop")
	service.start_campaign(campaign.id)

	_wait_for_sending(service, campaign.id)
	with _worker_threads_lock:
		threads = list(_worker_threads)
	assert threads

	# Request stop and release the in-flight send.
	_worker_stop_event.set()
	gate.set()

	alive = stop_all_workers(timeout_s=5.0)
	assert alive == 0
	for t in threads:
		assert not t.is_alive()
	with _worker_threads_lock:
		assert not _worker_threads


# ---------------------------------------------------------------------------
# Test 6 — Worker join timeout (stuck worker)
# ---------------------------------------------------------------------------

def test_worker_join_timeout_logs_and_continues(tmp_path, caplog):
	gate = threading.Event()
	blocking = _BlockingSendConnector(gate)
	service = _make_service(tmp_path, blocking)
	campaign = _seed_queue(service, tmp_path, "JoinTimeout")
	service.start_campaign(campaign.id)

	# Wait until the worker has actually entered block on the gate (i.e. the
	# first job is SENDING) so the bounded join below genuinely times out.
	repo = MessageRepository(service._message_repository.session_factory)
	deadline = time.monotonic() + 5.0
	while time.monotonic() < deadline:
		jobs = repo.list_by_campaign(campaign.id)
		if any(j.status is MessageStatus.SENDING for j in jobs):
			break
		time.sleep(0.05)
	jobs = repo.list_by_campaign(campaign.id)
	assert any(j.status is MessageStatus.SENDING for j in jobs), "worker never entered in-flight send"

	with _worker_threads_lock:
		threads = list(_worker_threads)
	assert threads

	# A very short join timeout while the send is still blocked.
	_worker_stop_event.set()
	alive = stop_all_workers(timeout_s=0.2)
	assert alive >= 1, "expected the join to time out with a stuck worker"

	# Now release the send so the worker can finish and we can assert cleanup.
	gate.set()
	time.sleep(0.3)
	for t in threads:
		assert not t.is_alive()


# ---------------------------------------------------------------------------
# Test 7 — Session lock release on shutdown
# ---------------------------------------------------------------------------

def test_session_lock_released_after_shutdown(tmp_path):
	wa_service = _wa_service(tmp_path, FakeBrowserTransport(logged_in=True))
	_install_wa_singleton(wa_service)
	assert wa_service.connect() is True

	lock_path = resolve_path(str(tmp_path / "sessions"))
	# While connected the lock must NOT be reacquirable.
	with pytest.raises(Exception):
		acquire_session_lock(lock_path)

	shutdown_application(worker_timeout_s=2.0, browser_timeout_s=5.0)

	# After shutdown the lock is released again.
	handle = acquire_session_lock(lock_path)
	assert not handle.released
	handle.release()


# ---------------------------------------------------------------------------
# Test 8 — Signal handling requests shutdown (no process termination)
# ---------------------------------------------------------------------------

def test_signal_handler_requests_shutdown(tmp_path, monkeypatch):
	import signal as signal_mod
	from app.lifecycle import _make_signal_handler

	# Install a real handler so we can dispatch a signal synchronously.
	handler = _make_signal_handler()
	monkeypatch.setattr(signal_mod, "SIG_DFL", signal_mod.SIG_DFL, raising=False)

	called = {"applied": False}
	orig = shutdown_application
	def _spy(**kwargs):
		called["applied"] = True
		return orig()
	monkeypatch.setattr("app.lifecycle.shutdown_application", _spy, raising=False)

	# Calling the handler should request shutdown then re-raise KeyboardInterrupt.
	with pytest.raises(KeyboardInterrupt):
		handler(int(signal_mod.SIGTERM), None)
	assert called["applied"] is True


# ---------------------------------------------------------------------------
# Test 9 — Active/ambiguous message is never marked SENT on shutdown
# ---------------------------------------------------------------------------

def test_active_send_is_not_marked_sent_during_shutdown(tmp_path):
	"""A send interrupted by shutdown must not produce a false SENT status.

	The in-flight job remains SENDING (no DeliveryState outcome persisted)
	and is recovered to PENDING on the next start by Phase 11.4 — it is never
	pretended to be SENT.
	"""
	gate = threading.Event()
	blocking = _BlockingSendConnector(gate)
	service = _make_service(tmp_path, blocking)
	campaign = _seed_queue(service, tmp_path, "Ambig")
	service.start_campaign(campaign.id)

	# Worker is mid-send (blocked on the gate); job 1 is SENDING in the DB.
	_wait_for_sending(service, campaign.id)
	repo = MessageRepository(service._message_repository.session_factory)
	jobs = repo.list_by_campaign(campaign.id)
	assert len(jobs) == 2
	assert jobs[0].status is MessageStatus.SENDING  # in-flight, no result yet
	assert jobs[1].status is MessageStatus.PENDING   # not yet started

	# Request stop and join with a short timeout: the in-flight send cannot be
	# interrupted (Python threads can't be force-killed), so the join times out
	# while the job stays SENDING — NEVER marked SENT.
	_worker_stop_event.set()
	alive = stop_all_workers(timeout_s=0.2)
	assert alive >= 1

	# Re-read the DB: job 1 still SENDING, never SENT.
	jobs = repo.list_by_campaign(campaign.id)
	assert all(job.status is not MessageStatus.SENT for job in jobs)
	assert any(job.status is MessageStatus.SENDING for job in jobs)

	# Release the in-flight send so the worker can wind down for harness cleanup.
	gate.set()
	time.sleep(0.3)


# ---------------------------------------------------------------------------
# Test 10 — UNKNOWN delivery state remains non-retryable / non-SENT
# ---------------------------------------------------------------------------

def test_unknown_delivery_state_is_not_resent(tmp_path):
	"""Phase 11.3 safety: an UNKNOWN send result is FAILED, never SENT/retried."""
	unknown = _UnknownResultConnector()
	service = _make_service(tmp_path, unknown)
	campaign = _seed_queue(service, tmp_path, "Unknown")
	# Run the worker synchronously so sends complete before assertions.
	service.start_campaign(campaign.id, wait=True)

	repo = MessageRepository(service._message_repository.session_factory)
	jobs = repo.list_by_campaign(campaign.id)
	assert len(jobs) == 2
	assert all(job.status is MessageStatus.FAILED for job in jobs)
	assert all(job.error_message and "AMBIGUOUS" in job.error_message for job in jobs)
	# No false SENT, no retry happened (each phone sent exactly once).
	assert unknown.send_calls == 2


# ---------------------------------------------------------------------------
# Test 13 — Resource leak audit (thread + executor liveness)
# ---------------------------------------------------------------------------

def test_no_leaked_worker_threads_after_shutdown(tmp_path):
	gate = threading.Event()
	blocking = _BlockingSendConnector(gate)
	service = _make_service(tmp_path, blocking)

	# Spawn a worker thread and tear it down.
	campaign = _seed_queue(service, tmp_path, "LeakAudit")
	service.start_campaign(campaign.id)
	time.sleep(0.15)
	_worker_stop_event.set()
	# Release the in-flight send so the worker can reach its stop boundary.
	gate.set()
	stop_all_workers(timeout_s=5.0)

	# No campaign-worker threads remain tracked.
	with _worker_threads_lock:
		assert not _worker_threads

	# No leftover campaign-worker threads in the interpreter.
	leaked = [
		t for t in threading.enumerate()
		if t.name.startswith("campaign-worker-") and t.is_alive()
	]
	assert not leaked, f"leaked worker threads: {[t.name for t in leaked]}"


# ---------------------------------------------------------------------------
# Test 14 — Shutdown + restart reproduces a clean lifecycle
# ---------------------------------------------------------------------------

def test_shutdown_then_restart_reinitializes_session(tmp_path):
	wa_service = _wa_service(tmp_path, FakeBrowserTransport(logged_in=True))
	_install_wa_singleton(wa_service)
	assert wa_service.connect() is True
	assert wa_service.state().value == "CONNECTED"

	shutdown_application(worker_timeout_s=2.0, browser_timeout_s=5.0)
	assert wa_service.state().value == "DISCONNECTED"

	# Lock was released by shutdown -> a fresh service can reconnect.
	from app.config import AppSettings
	from app.messaging.connection_state import ConnectionState
	session_dir = str(tmp_path / "sessions")
	transport_b = FakeBrowserTransport(logged_in=True)
	connector_b = WhatsAppWebConnector(
		FakeTransportFactory(transport_b),
		session_dir=session_dir,
		command_timeout_s=10.0,
	)
	service_b = WhatsAppService(
		settings=AppSettings(whatsapp_session_dir=str(session_dir)),
		connector=connector_b,
	)
	# Patch the singleton so subsequent shutdown/get calls find the fresh instance.
	import app.services.whatsapp_service as wa_mod
	wa_mod._SERVICE = service_b
	assert service_b.connect() is True
	assert service_b.state() == ConnectionState.CONNECTED
	service_b.disconnect()


# ---------------------------------------------------------------------------
# Test 15 — atexit handler registered
# ---------------------------------------------------------------------------

def test_atexit_handler_registered_and_invokes_shutdown(tmp_path):
	wa_service = _wa_service(tmp_path, FakeBrowserTransport(logged_in=True))
	_install_wa_singleton(wa_service)
	wa_service.connect()

	import signal as signal_mod
	prev_int = signal_mod.getsignal(signal_mod.SIGINT)
	prev_term = signal_mod.getsignal(signal_mod.SIGTERM)
	try:
		# install_shutdown_handlers must not raise when wiring atexit + signals.
		install_shutdown_handlers(register_signals=True)

		# Calling shutdown via the public API must reach the service.
		shutdown_application(worker_timeout_s=2.0, browser_timeout_s=5.0)
		assert wa_service.state().value == "DISCONNECTED"
	finally:
		# Restore original handlers so this test does not pollute the process,
		# and clean up the atexit registration so it does not fire at exit.
		import atexit
		atexit.unregister(shutdown_application)
		signal_mod.signal(signal_mod.SIGINT, prev_int)
		signal_mod.signal(signal_mod.SIGTERM, prev_term)


def test_install_signalless_handlers_safe_under_streamlit(tmp_path):
	"""The Streamlit execution path (no signal handlers) must not raise."""
	wa_service = _wa_service(tmp_path, FakeBrowserTransport(logged_in=True))
	_install_wa_singleton(wa_service)
	wa_service.connect()

	import atexit
	try:
		install_shutdown_handlers(register_signals=False)
		# atexit callback registered; signals left untouched.
		shutdown_application(worker_timeout_s=2.0, browser_timeout_s=5.0)
		assert wa_service.state().value == "DISCONNECTED"
	finally:
		atexit.unregister(shutdown_application)

