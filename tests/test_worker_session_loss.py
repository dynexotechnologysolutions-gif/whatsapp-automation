from __future__ import annotations

from pathlib import Path

import pytest

from app.database.connection import get_session_factory, initialize_database
from app.messaging.base import MessagingConnector, SendResult
from app.models import CampaignStatus, MessageStatus
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.contact_repository import ContactRepository
from app.repositories.message_repository import MessageRepository
from app.repositories.template_repository import TemplateRepository
from app.services.campaign_service import CampaignService
from app.services.csv_service import CSVService
from app.services.template_service import TemplateService
from app.worker.campaign_worker import CampaignWorker


class _SessionLossConnector(MessagingConnector):
	"""Sends successfully for ``ok_until`` calls, then reports session loss."""

	def __init__(self, ok_until: int) -> None:
		self._ok_until = ok_until
		self._calls = 0

	def connect(self) -> bool:
		return True

	def is_connected(self) -> bool:
		return True

	def send_message(self, phone_number: str, message: str) -> SendResult:
		self._calls += 1
		if self._calls <= self._ok_until:
			return SendResult(success=True, message_id=f"mid-{self._calls}")
		return SendResult(success=False, error="WhatsApp session lost")

	def disconnect(self) -> None:
		pass


class _NeverConnectedConnector(MessagingConnector):
	"""is_connected() always False; sends fail with a controlled error."""

	def connect(self) -> bool:
		return False

	def is_connected(self) -> bool:
		return False

	def send_message(self, phone_number: str, message: str) -> SendResult:
		return SendResult(success=False, error="WhatsApp session not connected.")

	def disconnect(self) -> None:
		pass


def _database_url(tmp_path) -> str:
	return f"sqlite:///{(tmp_path / 'app.db').as_posix()}"


def _write_csv(tmp_path, name: str, content: str) -> Path:
	file_path = tmp_path / name
	file_path.write_text(content, encoding="utf-8")
	return file_path


@pytest.fixture()
def services(tmp_path):
	initialize_database(_database_url(tmp_path))
	session_factory = get_session_factory(_database_url(tmp_path))
	service = CampaignService(
		campaign_repository=CampaignRepository(session_factory),
		contact_repository=ContactRepository(session_factory),
		template_repository=TemplateRepository(session_factory),
		message_repository=MessageRepository(session_factory),
		csv_service=CSVService(ContactRepository(session_factory)),
		template_service=TemplateService(TemplateRepository(session_factory)),
	)
	return service, session_factory


def _queued_campaign(service, tmp_path, name: str) -> int:
	campaign = service.create_campaign(name)
	csv = "business_name,phone,owner_name\n"
	csv += "".join(f"Biz{i},+91987654321{i},Owner{i}\n" for i in range(3))
	service.import_contacts(campaign.id, _write_csv(tmp_path, f"{name}.csv", csv))
	template = service._template_service.create_template(f"Template {name}", "Hello {{business_name}}!")
	service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)
	return campaign.id


def _worker(session_factory, connector):
	return CampaignWorker(
		connector=connector,
		message_repository=MessageRepository(session_factory),
		campaign_repository=CampaignRepository(session_factory),
	)


def test_worker_session_loss_first_sent_then_failed(services, tmp_path):
	service, session_factory = services
	campaign_id = _queued_campaign(service, tmp_path, "Lossy")
	worker = _worker(session_factory, _SessionLossConnector(ok_until=1))

	run = worker.process_pending_jobs(campaign_id)

	# Phase 12: the worker never crashes on session loss. The first job was
	# sent; the job that hit the lost session is FAILED (ambiguous), the rest
	# stay PENDING and the campaign is paused so it can be resumed after
	# reconnecting.
	assert run.sent == 1
	assert run.failed == 1
	assert run.skipped == 1
	assert run.campaign_status == CampaignStatus.PAUSED
	message_repo = MessageRepository(session_factory)
	statuses = message_repo.counts_by_status(campaign_id)
	assert statuses.get(MessageStatus.SENT, 0) == 1
	assert statuses.get(MessageStatus.FAILED, 0) == 1
	assert statuses.get(MessageStatus.PENDING, 0) == 1

	failed_jobs = [
		job
		for job in message_repo.list_by_campaign(campaign_id)
		if job.status == MessageStatus.FAILED
	]
	assert failed_jobs
	assert "WhatsApp session lost" in failed_jobs[0].error_message


def test_worker_never_connected_marks_jobs_failed(services, tmp_path):
	service, session_factory = services
	campaign_id = _queued_campaign(service, tmp_path, "NeverConn")
	worker = _worker(session_factory, _NeverConnectedConnector())

	run = worker.process_pending_jobs(campaign_id)

	# Phase 12: an unreachable connection stops the pass after the first job;
	# remaining jobs stay PENDING for a later Resume.
	assert run.sent == 0
	assert run.failed == 1
	assert run.skipped == 2
	assert run.campaign_status == CampaignStatus.PAUSED
	message_repo = MessageRepository(session_factory)
	assert message_repo.counts_by_status(campaign_id).get(MessageStatus.FAILED, 0) == 1
	assert message_repo.counts_by_status(campaign_id).get(MessageStatus.PENDING, 0) == 2


def test_worker_sends_persist_sent_jobs(services, tmp_path):
	service, session_factory = services
	campaign_id = _queued_campaign(service, tmp_path, "Ok")
	worker = _worker(session_factory, _SessionLossConnector(ok_until=99))

	run = worker.process_pending_jobs(campaign_id)

	assert run.sent == 3
	assert run.failed == 0
	assert run.campaign_status == CampaignStatus.COMPLETED
	message_repo = MessageRepository(session_factory)
	assert message_repo.counts_by_status(campaign_id).get(MessageStatus.SENT, 0) == 3


def test_campaign_service_accepts_injected_connector(services, tmp_path):
	service, session_factory = services
	campaign_id = _queued_campaign(service, tmp_path, "Injected")
	injected = _SessionLossConnector(ok_until=99)
	service_with_connector = CampaignService(
		campaign_repository=CampaignRepository(session_factory),
		contact_repository=ContactRepository(session_factory),
		template_repository=TemplateRepository(session_factory),
		message_repository=MessageRepository(session_factory),
		connector=injected,
	)
	service_with_connector.start_campaign(campaign_id, wait=True)
	assert service_with_connector.get_campaign(campaign_id).status == CampaignStatus.COMPLETED
	assert injected._calls == 3
