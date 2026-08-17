from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path

import pytest

from app.database.connection import get_session_factory, initialize_database
from app.messaging.base import DeliveryState, SendResult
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

CSV_FIVE = (
	"business_name,phone\n"
	"Acme,9876543210\n"
	"Globex,9876543211\n"
	"Initech,9876543212\n"
	"Umbrella,9876543213\n"
	"Hooli,9876543214\n"
)
TEMPLATE = "Hi {{business_name}}"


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


class _AfterSendConnector(WhatsAppWebConnector):
	"""Wrapper that runs a callback after each successful send (test hook)."""

	def __init__(self, transport, **kwargs):
		self.factory = FakeTransportFactory(transport)
		super().__init__(self.factory, session_dir="./storage/sessions/whatsapp", command_timeout_s=10.0, **kwargs)
		self.after_send = None
		self.success_count = 0

	def send_message(self, phone_number, message):
		result = super().send_message(phone_number, message)
		if result.success:
			self.success_count += 1
			if self.after_send is not None:
				self.after_send(self, self.success_count)
		return result


class _UnknownDeliverTransport(FakeBrowserTransport):
	"""send_and_verify returns UNKNOWN (no confirmation) for specific phones."""

	def __init__(self, *, unknown_phones, **kwargs):
		super().__init__(**kwargs)
		self.unknown_phones = set(unknown_phones)
		self._last_open_phone: str | None = None

	def open_chat(self, phone_digits: str) -> None:
		self._last_open_phone = phone_digits
		return super().open_chat(phone_digits)

	def send_and_verify(self) -> SendResult:
		if self._last_open_phone in self.unknown_phones:
			self.commands.append(("send_and_verify",))
			return SendResult(success=False, error="No confirmation observed", delivery_state=DeliveryState.UNKNOWN)
		return super().send_and_verify()


def _typed_messages(transport) -> list[str]:
	return [cmd[1] for cmd in transport.commands if cmd[0] == "type_message"]


def _open_chats(transport) -> list[tuple]:
	return [cmd for cmd in transport.commands if cmd[0] == "open_chat"]


def test_a_worker_processes_five_jobs_in_one_pass(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	with _e2e_env(tmp_path, transport) as (service, _session_factory, _connector):
		campaign, _ = _queue_campaign(service, tmp_path, "ContA", CSV_FIVE, TEMPLATE)
		service.start_campaign(campaign.id, wait=True)

		assert service.get_campaign(campaign.id).status == CampaignStatus.COMPLETED
		jobs = service.list_campaign_jobs(campaign.id)
		assert len(jobs) == 5
		assert {job.status for job in jobs} == {MessageStatus.SENT}
		assert len(_typed_messages(transport)) == 5


def test_b_campaign_stays_running_until_all_jobs_done(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	connector = _AfterSendConnector(transport)
	with _e2e_env(tmp_path, transport, connector=connector) as (service, _session_factory, _connector):
		campaign, _ = _queue_campaign(service, tmp_path, "ContB", CSV_FIVE, TEMPLATE)
		snapshots = []

		def _record(conn, _count):
			snapshots.append(service.get_campaign(campaign.id).status)

		connector.after_send = _record
		service.start_campaign(campaign.id, wait=True)

		# After every send the campaign is still RUNNING (never PAUSED) — the
		# worker does not pause between messages; only the final completion
		# transition happens after the last send.
		assert snapshots == [CampaignStatus.RUNNING] * 5
		assert service.get_campaign(campaign.id).status == CampaignStatus.COMPLETED


def test_c_pause_after_two_keeps_three_pending_resume_continues(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	connector = _AfterSendConnector(transport)
	with _e2e_env(tmp_path, transport, connector=connector) as (service, _session_factory, _connector):
		campaign, _ = _queue_campaign(service, tmp_path, "ContC", CSV_FIVE, TEMPLATE)

		def _pause_after_two(conn, count):
			if count == 2:
				service.pause_campaign(campaign.id)

		connector.after_send = _pause_after_two
		service.start_campaign(campaign.id, wait=True)

		assert service.get_campaign(campaign.id).status == CampaignStatus.PAUSED
		by_phone = {job.phone: job for job in service.list_campaign_jobs(campaign.id)}
		assert sum(1 for j in by_phone.values() if j.status == MessageStatus.SENT) == 2
		assert sum(1 for j in by_phone.values() if j.status == MessageStatus.PENDING) == 3
		assert len(_typed_messages(transport)) == 2

		service.resume_campaign(campaign.id, wait=True)
		assert service.get_campaign(campaign.id).status == CampaignStatus.COMPLETED
		jobs = service.list_campaign_jobs(campaign.id)
		assert {job.status for job in jobs} == {MessageStatus.SENT}
		typed = _typed_messages(transport)
		assert len(typed) == 5
		assert len(set(typed)) == 5  # already-sent jobs were never re-sent


def test_d_browser_launched_once_for_full_campaign(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	factory = FakeTransportFactory(transport)
	connector = WhatsAppWebConnector(factory, session_dir=str(tmp_path / "sessions"), command_timeout_s=10.0)
	with _e2e_env(tmp_path, transport, connector=connector) as (service, _session_factory, _connector):
		campaign, _ = _queue_campaign(service, tmp_path, "ContD", CSV_FIVE, TEMPLATE)
		service.start_campaign(campaign.id, wait=True)

		assert factory.call_count == 1  # one browser launch for all five messages
		assert service.get_campaign(campaign.id).status == CampaignStatus.COMPLETED


def test_e_same_page_reused_no_reload_between_messages(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	with _e2e_env(tmp_path, transport) as (service, _session_factory, _connector):
		campaign, _ = _queue_campaign(service, tmp_path, "ContE", CSV_FIVE, TEMPLATE)
		service.start_campaign(campaign.id, wait=True)

		assert transport.deep_link_reloads == 0  # every chat switched in-app, no reload
		assert transport.commands.count(("open",)) == 1
		assert len(_open_chats(transport)) == 5
		assert ("close",) not in transport.commands


def test_f_browser_launch_count_stays_one_across_pause_resume(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	connector = _AfterSendConnector(transport)
	with _e2e_env(tmp_path, transport, connector=connector) as (service, _session_factory, _connector):
		campaign, _ = _queue_campaign(service, tmp_path, "ContF", CSV_FIVE, TEMPLATE)

		def _pause_after_two(conn, count):
			if count == 2:
				service.pause_campaign(campaign.id)

		connector.after_send = _pause_after_two
		service.start_campaign(campaign.id, wait=True)
		assert service.get_campaign(campaign.id).status == CampaignStatus.PAUSED
		assert connector.factory.call_count == 1

		service.resume_campaign(campaign.id, wait=True)
		assert service.get_campaign(campaign.id).status == CampaignStatus.COMPLETED
		assert connector.factory.call_count == 1  # still the same browser after pause + resume


def test_g_no_disconnect_during_campaign(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	with _e2e_env(tmp_path, transport) as (service, _session_factory, _connector):
		campaign, _ = _queue_campaign(service, tmp_path, "ContG", CSV_FIVE, TEMPLATE)
		service.start_campaign(campaign.id, wait=True)

		assert transport.opened is True
		assert transport.closed is False
		assert ("close",) not in transport.commands  # never disconnected mid-campaign


def test_h_unknown_delivery_not_auto_retried(tmp_path):
	transport = _UnknownDeliverTransport(logged_in=True, unknown_phones={"919876543211"})
	with _e2e_env(tmp_path, transport) as (service, _session_factory, _connector):
		campaign, _ = _queue_campaign(service, tmp_path, "ContH", CSV_FIVE, TEMPLATE)
		service.start_campaign(campaign.id, wait=True)

		by_phone = {job.phone: job for job in service.list_campaign_jobs(campaign.id)}
		assert by_phone["+919876543211"].status == MessageStatus.FAILED
		assert "AMBIGUOUS" in (by_phone["+919876543211"].error_message or "")
		assert by_phone["+919876543211"].attempt_count == 1
		assert sum(1 for j in by_phone.values() if j.status == MessageStatus.SENT) == 4
		assert service.get_campaign(campaign.id).status == CampaignStatus.COMPLETED
		assert len(_typed_messages(transport)) == 5  # UNKNOWN job sent once, never retried


def test_i_connection_loss_stops_pass_remaining_pending(tmp_path):
	transport = ScriptedBrowserTransport(logged_in=True, chat_ready=True, session_lost_phones={"919876543211"})
	with _e2e_env(tmp_path, transport) as (service, _session_factory, connector):
		campaign, _ = _queue_campaign(service, tmp_path, "ContI", CSV_FIVE, TEMPLATE)
		service.start_campaign(campaign.id, wait=True)

		by_phone = {job.phone: job for job in service.list_campaign_jobs(campaign.id)}
		assert by_phone["+919876543210"].status == MessageStatus.SENT
		assert by_phone["+919876543211"].status == MessageStatus.FAILED
		assert "session lost" in (by_phone["+919876543211"].error_message or "").lower()
		assert by_phone["+919876543212"].status == MessageStatus.PENDING
		assert by_phone["+919876543213"].status == MessageStatus.PENDING
		assert by_phone["+919876543214"].status == MessageStatus.PENDING
		assert service.get_campaign(campaign.id).status == CampaignStatus.PAUSED
		assert len(_typed_messages(transport)) == 1  # no send after the loss
		assert len(_open_chats(transport)) == 2
		assert connector.executor is not None and connector.executor.dead


def test_j_rate_limit_enforced_between_sends(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	with _e2e_env(tmp_path, transport) as (service, session_factory, _connector):
		campaign, _ = _queue_campaign(service, tmp_path, "ContJ", CSV_FIVE, TEMPLATE)
		worker = CampaignWorker(
			connector=_connector,
			message_repository=MessageRepository(session_factory),
			campaign_repository=CampaignRepository(session_factory),
			rate_limit_enabled=True,
			min_send_interval_seconds=0.15,
		)
		started = time.monotonic()
		worker.process_pending_jobs(campaign.id)
		elapsed = time.monotonic() - started

		assert elapsed >= 0.25  # two enforced intervals across three+ sends
		assert service.get_campaign(campaign.id).status == CampaignStatus.COMPLETED
		assert {job.status for job in service.list_campaign_jobs(campaign.id)} == {MessageStatus.SENT}


def test_k_stop_interrupts_processing(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	connector = _AfterSendConnector(transport)
	with _e2e_env(tmp_path, transport, connector=connector) as (service, _session_factory, _connector):
		campaign, _ = _queue_campaign(service, tmp_path, "ContK", CSV_FIVE, TEMPLATE)

		def _stop_after_one(conn, count):
			if count == 1:
				service.stop_campaign(campaign.id)

		connector.after_send = _stop_after_one
		service.start_campaign(campaign.id, wait=True)

		assert service.get_campaign(campaign.id).status == CampaignStatus.STOPPED
		by_phone = {job.phone: job for job in service.list_campaign_jobs(campaign.id)}
		assert sum(1 for j in by_phone.values() if j.status == MessageStatus.SENT) == 1
		assert sum(1 for j in by_phone.values() if j.status == MessageStatus.PENDING) == 4
		assert len(_typed_messages(transport)) == 1


def test_l_browser_session_reused_no_reopen_between_messages(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	with _e2e_env(tmp_path, transport) as (service, _session_factory, _connector):
		campaign, _ = _queue_campaign(service, tmp_path, "ContL", CSV_FIVE, TEMPLATE)
		service.start_campaign(campaign.id, wait=True)

		# Exactly one browser open + one WhatsApp load for the whole campaign:
		# the same persistent context/page served every message.
		assert transport.commands.count(("open",)) == 1
		assert transport.commands.count(("load_wa",)) == 1
		assert len(_open_chats(transport)) == 5
		assert ("close",) not in transport.commands


def test_new_number_falls_back_to_deep_link_reload_once(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True, search_fails_for={"919876543212"})
	with _e2e_env(tmp_path, transport) as (service, _session_factory, _connector):
		campaign, _ = _queue_campaign(service, tmp_path, "ContNew", CSV_FIVE, TEMPLATE)
		service.start_campaign(campaign.id, wait=True)

		assert transport.deep_link_reloads == 1  # only the new number reloaded once
		assert {job.status for job in service.list_campaign_jobs(campaign.id)} == {MessageStatus.SENT}
		assert service.get_campaign(campaign.id).status == CampaignStatus.COMPLETED


def test_recover_stale_campaigns_runs_once_per_process(monkeypatch, tmp_path):
	"""Regression: startup recovery must never run on every Streamlit rerun.

	A per-rerun recovery was pausing RUNNING campaigns mid-pass, forcing a
	manual Resume after every message (Phase 12 one-message-per-run root cause).
	"""
	import app.services.campaign_service as campaign_service

	from app.models.campaign import Campaign

	database_url = f"sqlite:///{(tmp_path / 'recover.db').as_posix()}"
	initialize_database(database_url)
	session_factory = get_session_factory(database_url)
	repo = CampaignRepository(session_factory)
	campaign = repo.create(Campaign(name="RecoverOnce", status=CampaignStatus.RUNNING))
	monkeypatch.setenv("DATABASE_URL", database_url)

	campaign_service._stale_recovery_done = False
	try:
		campaign_service.recover_stale_campaigns_once()  # process startup -> recovers
		assert repo.get_by_id(campaign.id).status == CampaignStatus.PAUSED

		# A campaign started AFTER the first recovery (e.g. user clicks Start)
		# must never be paused by a later rerun calling the same function.
		repo.update(campaign.id, status=CampaignStatus.RUNNING)
		campaign_service.recover_stale_campaigns_once()
		assert repo.get_by_id(campaign.id).status == CampaignStatus.RUNNING  # guard held
	finally:
		campaign_service._stale_recovery_done = False


def test_background_worker_survives_streamlit_rerun_recovery(tmp_path):
	"""End-to-end: a background (daemon) campaign pass completes all jobs even
	when Streamlit reruns fire the startup recovery after every send, because
	recovery is now once-per-process."""
	import app.services.campaign_service as campaign_service

	transport = FakeBrowserTransport(logged_in=True, send_verified=True, chat_ready=True)
	connector = _AfterSendConnector(transport)
	with _e2e_env(tmp_path, transport, connector=connector) as (service, _session_factory, _connector):
		campaign, _ = _queue_campaign(service, tmp_path, "RerunSim", CSV_FIVE, TEMPLATE)

		campaign_service._stale_recovery_done = False
		try:
			# Startup recovery runs while nothing is RUNNING yet.
			campaign_service.recover_stale_campaigns_once()
			assert campaign_service._stale_recovery_done is True

			# Every subsequent rerun (here: after each send) is a no-op.
			def _rerun_after_send(conn, count):
				campaign_service.recover_stale_campaigns_once()

			connector.after_send = _rerun_after_send

			service.start_campaign(campaign.id, wait=False)  # daemon worker, like the app
			deadline = time.monotonic() + 15
			while time.monotonic() < deadline:
				if service.get_campaign(campaign.id).status == CampaignStatus.COMPLETED:
					break
				time.sleep(0.05)

			assert service.get_campaign(campaign.id).status == CampaignStatus.COMPLETED
			assert {job.status for job in service.list_campaign_jobs(campaign.id)} == {MessageStatus.SENT}
			assert len(_typed_messages(transport)) == 5
		finally:
			campaign_service._stale_recovery_done = False