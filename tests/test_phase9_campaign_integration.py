from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

import pytest

from app.database.connection import get_session_factory, initialize_database
from app.messaging.whatsapp_web_connector import WhatsAppWebConnector
from app.models import CampaignStatus, MessageStatus
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.contact_repository import ContactRepository
from app.repositories.message_repository import MessageRepository
from app.repositories.template_repository import TemplateRepository
from app.services.campaign_service import CampaignService
from app.services.csv_service import CSVService
from app.services.template_service import TemplateService
from app.worker.campaign_worker import CampaignWorker
from tests.fakes import FakeBrowserTransport, FakeTransportFactory, ScriptedBrowserTransport


def _write_csv(tmp_path, name: str, content: str) -> Path:
	file_path = tmp_path / name
	file_path.write_text(content, encoding="utf-8")
	return file_path


@contextmanager
def _e2e_env(tmp_path, transport, connector=None):
	"""Full application chain with the real WhatsAppWebConnector + fake browser."""
	database_url = f"sqlite:///{(tmp_path / 'app.db').as_posix()}"
	initialize_database(database_url)
	session_factory = get_session_factory(database_url)
	connector = connector or WhatsAppWebConnector(
		FakeTransportFactory(transport),
		session_dir=str(tmp_path / "sessions"),
		command_timeout_s=10.0,
	)
	service = CampaignService(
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
		connector=connector,
	)
	try:
		yield service, session_factory, connector
	finally:
		connector.shutdown(timeout_s=5.0)


def _queue_campaign(service: CampaignService, tmp_path, name: str, csv_content: str, template_content: str):
	campaign = service.create_campaign(name)
	service.import_contacts(campaign.id, _write_csv(tmp_path, f"{name}.csv", csv_content))
	template = service._template_service.create_template(f"Template {name}", template_content)
	service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)
	return campaign, template


CSV_TWO = "business_name,phone\nAcme,9876543210\nGlobex,9876543211\n"
CSV_THREE = "business_name,phone\nAcme,9876543210\nGlobex,9876543211\nInitech,9876543212\n"
TEMPLATE = "Hi {{business_name}}"


def test_e2e_full_campaign_chain(tmp_path):
	"""Campaign -> contacts -> template -> jobs -> READY -> worker -> connector
	-> executor -> transport -> SENT -> COMPLETED."""
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	with _e2e_env(tmp_path, transport) as (service, _session_factory, _connector):
		campaign, _ = _queue_campaign(service, tmp_path, "E2E", CSV_TWO, TEMPLATE)

		jobs = service.list_campaign_jobs(campaign.id)
		assert len(jobs) == 2
		assert all(job.status == MessageStatus.PENDING for job in jobs)
		assert [job.message for job in jobs] == ["Hi Acme", "Hi Globex"]  # snapshots persisted

		updated = service.start_campaign(campaign.id, wait=True)
		assert updated.status == CampaignStatus.RUNNING  # returned before the synchronous pass

		refreshed = service.get_campaign(campaign.id)
		assert refreshed.status == CampaignStatus.COMPLETED
		assert refreshed.started_at is not None
		assert refreshed.completed_at is not None

		sent_jobs = service.list_campaign_jobs(campaign.id)
		assert {job.status for job in sent_jobs} == {MessageStatus.SENT}
		assert all(job.sent_at is not None for job in sent_jobs)

		opens = [cmd for cmd in transport.commands if cmd[0] == "open_chat"]
		assert opens == [("open_chat", "919876543210"), ("open_chat", "919876543211")]
		typed = [cmd[1] for cmd in transport.commands if cmd[0] == "type_message"]
		assert typed == ["Hi Acme", "Hi Globex"]  # exact stored snapshots reached the browser


def test_message_snapshot_survives_template_edit(tmp_path):
	"""After jobs are queued, editing the template must never change what is sent."""
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	with _e2e_env(tmp_path, transport) as (service, _session_factory, _connector):
		campaign, template = _queue_campaign(service, tmp_path, "Snap", CSV_TWO, "Hi {{business_name}} v1")

		service._template_service.update_template(template.id, content="Hi {{business_name}} v2")

		service.start_campaign(campaign.id, wait=True)
		typed = [cmd[1] for cmd in transport.commands if cmd[0] == "type_message"]
		assert typed == ["Hi Acme v1", "Hi Globex v1"]  # original snapshot, never re-rendered
		assert "v2" not in " ".join(typed)

		jobs = service.list_campaign_jobs(campaign.id)
		assert [job.message for job in jobs] == ["Hi Acme v1", "Hi Globex v1"]


def test_failure_e2e_isolation_and_error_persistence(tmp_path):
	transport = ScriptedBrowserTransport(logged_in=True, chat_ready=True, fail_phones={"919876543211"})
	with _e2e_env(tmp_path, transport) as (service, _session_factory, connector):
		campaign, _ = _queue_campaign(service, tmp_path, "Fail", CSV_THREE, TEMPLATE)
		service.start_campaign(campaign.id, wait=True)

		jobs = service.list_campaign_jobs(campaign.id)
		by_phone = {job.phone: job for job in jobs}
		assert by_phone["+919876543210"].status == MessageStatus.SENT
		assert by_phone["+919876543211"].status == MessageStatus.FAILED
		assert by_phone["+919876543212"].status == MessageStatus.SENT

		failed = by_phone["+919876543211"]
		assert failed.error_message is not None  # error persisted to the database
		assert "simulated" in failed.error_message.lower()

		assert service.get_campaign(campaign.id).status == CampaignStatus.COMPLETED
		assert connector.executor is not None and not connector.executor.dead  # browser survived


def test_browser_session_loss_e2e_no_resend_and_consistent_state(tmp_path):
	transport = ScriptedBrowserTransport(logged_in=True, chat_ready=True, session_lost_phones={"919876543211"})
	with _e2e_env(tmp_path, transport) as (service, _session_factory, connector):
		campaign, _ = _queue_campaign(service, tmp_path, "Loss", CSV_THREE, TEMPLATE)
		service.start_campaign(campaign.id, wait=True)

		jobs = service.list_campaign_jobs(campaign.id)
		by_phone = {job.phone: job for job in jobs}
		assert by_phone["+919876543210"].status == MessageStatus.SENT
		assert by_phone["+919876543211"].status == MessageStatus.FAILED
		assert "session lost" in (by_phone["+919876543211"].error_message or "").lower()
		# Phase 12: a lost session stops the pass; remaining jobs stay PENDING
		# for a later Resume instead of being failed one by one.
		assert by_phone["+919876543212"].status == MessageStatus.PENDING

		typed = [cmd[1] for cmd in transport.commands if cmd[0] == "type_message"]
		assert typed == ["Hi Acme"]  # the SENT job is never resent and no job sends after the loss
		opens = [cmd[0] for cmd in transport.commands if cmd[0] == "open_chat"]
		assert opens == ["open_chat", "open_chat"]  # job1 + the session-lost job2; job3 never reached transport

		assert connector.executor is not None and connector.executor.dead
		assert service.get_campaign(campaign.id).status == CampaignStatus.PAUSED  # resumable after reconnect
		assert service.get_campaign_stats(campaign.id).pending_work == 1


class _PauseAfterFirstSend(WhatsAppWebConnector):
	def __init__(self, transport, **kwargs):
		super().__init__(FakeTransportFactory(transport), session_dir="./storage/sessions/whatsapp", command_timeout_s=10.0, **kwargs)
		self.target_service = None
		self.target_campaign_id = None
		self.sent_count = 0

	def send_message(self, phone_number, message):
		result = super().send_message(phone_number, message)
		if result.success:
			self.sent_count += 1
			if self.sent_count == 1 and self.target_service is not None:
				self.target_service.pause_campaign(self.target_campaign_id)
		return result


def test_pause_resume_e2e(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	connector = _PauseAfterFirstSend(transport)
	with _e2e_env(tmp_path, transport, connector=connector) as (service, _session_factory, _connector):
		campaign, _ = _queue_campaign(service, tmp_path, "Pause", CSV_TWO, TEMPLATE)
		connector.target_service = service
		connector.target_campaign_id = campaign.id

		service.start_campaign(campaign.id, wait=True)
		assert service.get_campaign(campaign.id).status == CampaignStatus.PAUSED

		jobs = service.list_campaign_jobs(campaign.id)
		statuses = sorted(job.status for job in jobs)
		assert statuses == [MessageStatus.PENDING, MessageStatus.SENT]
		typed = [cmd[1] for cmd in transport.commands if cmd[0] == "type_message"]
		assert typed == ["Hi Acme"]  # worker stopped at the first job boundary

		service.resume_campaign(campaign.id, wait=True)
		assert service.get_campaign(campaign.id).status == CampaignStatus.COMPLETED
		jobs = service.list_campaign_jobs(campaign.id)
		assert {job.status for job in jobs} == {MessageStatus.SENT}
		typed = [cmd[1] for cmd in transport.commands if cmd[0] == "type_message"]
		assert typed == ["Hi Acme", "Hi Globex"]  # already-sent job was never resent


def test_stop_e2e(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	with _e2e_env(tmp_path, transport) as (service, _session_factory, connector):
		campaign, _ = _queue_campaign(service, tmp_path, "Stop", CSV_TWO, TEMPLATE)
		service.stop_campaign(campaign.id)
		assert service.get_campaign(campaign.id).status == CampaignStatus.STOPPED

		# The worker respects STOPPED: nothing is sent, jobs stay PENDING.
		worker = service._worker
		run = worker.process_pending_jobs(campaign.id)
		assert run.skipped == 2
		assert transport.commands == []
		assert {job.status for job in service.list_campaign_jobs(campaign.id)} == {MessageStatus.PENDING}

		# Requeue to READY is compatible with Phase 7: already-pending jobs resume.
		service.update_campaign(campaign.id, status=CampaignStatus.READY)
		assert service.get_campaign(campaign.id).status == CampaignStatus.READY
		service.start_campaign(campaign.id, wait=True)
		assert service.get_campaign(campaign.id).status == CampaignStatus.COMPLETED
		assert {job.status for job in service.list_campaign_jobs(campaign.id)} == {MessageStatus.SENT}


def test_campaign_isolation_e2e(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	with _e2e_env(tmp_path, transport) as (service, _session_factory, _connector):
		campaign_a, _ = _queue_campaign(service, tmp_path, "IsolA", CSV_TWO, "A {{business_name}}")
		campaign_b, _ = _queue_campaign(service, tmp_path, "IsolB", "business_name,phone\nInitech,9876543212\n", "B {{business_name}}")

		service.start_campaign(campaign_a.id, wait=True)
		typed = [cmd[1] for cmd in transport.commands if cmd[0] == "type_message"]
		assert typed == ["A Acme", "A Globex"]  # only A payloads, never B's
		assert service.get_campaign(campaign_a.id).status == CampaignStatus.COMPLETED
		assert service.get_campaign(campaign_b.id).status == CampaignStatus.READY

		service.start_campaign(campaign_b.id, wait=True)
		typed = [cmd[1] for cmd in transport.commands if cmd[0] == "type_message"]
		assert typed == ["A Acme", "A Globex", "B Initech"]

		assert len(service.list_campaign_jobs(campaign_a.id)) == 2
		assert len(service.list_campaign_jobs(campaign_b.id)) == 1
		assert all(job.campaign_id == campaign_a.id for job in service.list_campaign_jobs(campaign_a.id))


def test_idempotency_e2e(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	with _e2e_env(tmp_path, transport) as (service, _session_factory, _connector):
		campaign, _ = _queue_campaign(service, tmp_path, "Idem", CSV_TWO, TEMPLATE)
		service.start_campaign(campaign.id, wait=True)
		assert service.get_campaign(campaign.id).status == CampaignStatus.COMPLETED
		assert {job.status for job in service.list_campaign_jobs(campaign.id)} == {MessageStatus.SENT}

		before = list(transport.commands)
		run = service._worker.process_pending_jobs(campaign.id)
		assert run.processed == 0
		assert run.sent == 0
		assert transport.commands == before  # SENT jobs are never resent
		assert service.get_campaign_stats(campaign.id).progress_fraction == 1.0
