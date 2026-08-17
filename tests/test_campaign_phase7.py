from __future__ import annotations

from pathlib import Path

import pytest

from app.database.connection import get_session_factory, initialize_database
from app.messaging.mock_connector import MockConnector
from app.models import CampaignStatus, MessageStatus
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.contact_repository import ContactRepository
from app.repositories.message_repository import MessageRepository
from app.repositories.template_repository import TemplateRepository
from app.services.campaign_service import CampaignService
from app.services.csv_service import CSVService
from app.services.template_service import TemplateService
from app.worker.campaign_worker import CampaignWorker


def _database_url(tmp_path) -> str:
	return f"sqlite:///{(tmp_path / 'app.db').as_posix()}"


def _write_csv(tmp_path, name: str, content: str) -> Path:
	file_path = tmp_path / name
	file_path.write_text(content, encoding="utf-8")
	return file_path


@pytest.fixture()
def services(tmp_path):
	database_url = _database_url(tmp_path)
	initialize_database(database_url)
	session_factory = get_session_factory(database_url)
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
	)
	return service, session_factory


def _build_ready_campaign(service, tmp_path, name: str, csv_content: str, template_content: str):
	"""Create a queued (READY) campaign with contacts, template and message jobs."""
	campaign = service.create_campaign(name)
	service.import_contacts(campaign.id, _write_csv(tmp_path, f"{name}.csv", csv_content))
	template = service._template_service.create_template(f"Template {name}", template_content)
	service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)
	return campaign, template


CSV_ONE_CONTACT = "business_name,phone\nAcme,9876543210\n"
CSV_TWO_CONTACTS = "business_name,phone\nAcme,9876543210\nGlobex,9876543211\n"
TEMPLATE_CONTENT = "Hi {{business_name}}"


def test_campaign_summaries_batched(services, tmp_path):
	service, _ = services
	_build_ready_campaign(service, tmp_path, "A", CSV_ONE_CONTACT, TEMPLATE_CONTENT)
	_build_ready_campaign(service, tmp_path, "B", CSV_TWO_CONTACTS, TEMPLATE_CONTENT)

	summaries = service.get_campaign_summaries()
	assert len(summaries) == 2
	by_name = {summary.campaign.name: summary for summary in summaries}
	assert by_name["A"].contact_count == 1
	assert by_name["B"].contact_count == 2
	assert by_name["A"].template_name == "Template A"


def test_dashboard_metrics(services, tmp_path):
	service, _ = services
	_build_ready_campaign(service, tmp_path, "A", CSV_TWO_CONTACTS, TEMPLATE_CONTENT)

	metrics = service.get_dashboard_metrics()
	assert metrics.campaign_total == 1
	assert metrics.campaigns_by_status[CampaignStatus.READY] == 1
	assert metrics.contact_total == 2
	assert metrics.job_total == 2
	assert metrics.jobs_by_status[MessageStatus.PENDING] == 2
	assert metrics.pending_work == 2
	assert metrics.sent == 0
	assert metrics.failed == 0


def test_campaign_stats_progress(services, tmp_path):
	service, _ = services
	campaign, _ = _build_ready_campaign(service, tmp_path, "A", CSV_TWO_CONTACTS, TEMPLATE_CONTENT)

	stats = service.get_campaign_stats(campaign.id)
	assert stats is not None
	assert stats.total_jobs == 2
	assert stats.pending_work == 2
	assert stats.progress_fraction == 0.0

	service.start_campaign(campaign.id, wait=True)
	stats = service.get_campaign_stats(campaign.id)
	assert stats is not None
	assert stats.sent == 2
	assert stats.pending_work == 0
	assert stats.progress_fraction == 1.0
	assert stats.completed_count == 2


def test_start_campaign_completes_synchronously(services, tmp_path):
	service, _ = services
	campaign, _ = _build_ready_campaign(service, tmp_path, "A", CSV_TWO_CONTACTS, TEMPLATE_CONTENT)

	updated = service.start_campaign(campaign.id, wait=True)
	assert updated is not None
	assert updated.status == CampaignStatus.RUNNING  # returned before the worker pass in wait mode

	refreshed = service.get_campaign(campaign.id)
	assert refreshed is not None
	assert refreshed.status == CampaignStatus.COMPLETED
	assert refreshed.started_at is not None
	assert refreshed.completed_at is not None

	jobs = service._message_repository.list_by_campaign(campaign.id)
	assert {job.status for job in jobs} == {MessageStatus.SENT}


def test_start_campaign_invalid_state(services, tmp_path):
	service, _ = services
	campaign, _ = _build_ready_campaign(service, tmp_path, "A", CSV_ONE_CONTACT, TEMPLATE_CONTENT)
	service.start_campaign(campaign.id, wait=True)

	with pytest.raises(ValueError, match="Invalid campaign status transition from COMPLETED to RUNNING"):
		service.start_campaign(campaign.id, wait=True)


def test_pause_resume_stop_transitions(services, tmp_path):
	service, _ = services
	campaign, _ = _build_ready_campaign(service, tmp_path, "A", CSV_ONE_CONTACT, TEMPLATE_CONTENT)

	service.update_campaign(campaign.id, status=CampaignStatus.RUNNING)
	assert service.get_campaign(campaign.id).status == CampaignStatus.RUNNING

	paused = service.pause_campaign(campaign.id)
	assert paused is not None and paused.status == CampaignStatus.PAUSED

	resumed = service.resume_campaign(campaign.id, wait=True)
	assert resumed is not None and resumed.status == CampaignStatus.RUNNING
	assert service.get_campaign(campaign.id).status == CampaignStatus.COMPLETED

	campaign_b, _ = _build_ready_campaign(service, tmp_path, "B", CSV_ONE_CONTACT, TEMPLATE_CONTENT)
	stopped = service.stop_campaign(campaign_b.id)
	assert stopped is not None and stopped.status == CampaignStatus.STOPPED

	re_queued = service.update_campaign(campaign_b.id, status=CampaignStatus.READY)
	assert re_queued is not None and re_queued.status == CampaignStatus.READY


def test_worker_honors_pause_mid_pass(services, tmp_path):
	service, session_factory = services
	campaign, _ = _build_ready_campaign(service, tmp_path, "PauseMid", CSV_TWO_CONTACTS, TEMPLATE_CONTENT)

	class PauseOnFirstSend(MockConnector):
		def __init__(self):
			super().__init__()
			self.send_attempts = 0

		def send_message(self, phone_number, message):
			self.send_attempts += 1
			if self.send_attempts == 1:
				service.pause_campaign(campaign.id)
			return super().send_message(phone_number, message)

	worker = CampaignWorker(
		connector=PauseOnFirstSend(),
		message_repository=MessageRepository(session_factory),
		campaign_repository=CampaignRepository(session_factory),
	)

	run = worker.process_pending_jobs(campaign.id)
	assert run.sent == 1
	assert run.skipped == 1

	refreshed = service.get_campaign(campaign.id)
	assert refreshed.status == CampaignStatus.PAUSED

	statuses = sorted(job.status for job in service._message_repository.list_by_campaign(campaign.id))
	assert statuses == [MessageStatus.PENDING, MessageStatus.SENT]


def test_template_safe_delete(services, tmp_path):
	service, _ = services
	campaign, template = _build_ready_campaign(service, tmp_path, "A", CSV_ONE_CONTACT, TEMPLATE_CONTENT)

	job_count, campaign_count = service._template_service.get_template_usage(template.id)
	assert job_count == 1
	assert campaign_count == 1

	with pytest.raises(ValueError, match="in use"):
		service._template_service.delete_template_safe(template.id)

	unused = service._template_service.create_template("Unused", "Hi {{business_name}}")
	assert service._template_service.delete_template_safe(unused.id) is True

	assert service._template_service.delete_template_safe(99999) is False


def test_compute_progress_semantics(services):
	from app.ui.components.progress import compute_progress

	data = compute_progress(total=100, sent=60, failed=10, pending=30)
	assert data.fraction == 0.7
	assert data.completed == 70

	data = compute_progress(total=100, sent=0, failed=0, pending=100)
	assert data.fraction == 0.0

	data = compute_progress(total=0, sent=0, failed=0, pending=0)
	assert data.fraction == 0.0


def test_campaign_stats_batch_matches_single(services, tmp_path):
	service, _ = services
	campaign_a, _ = _build_ready_campaign(service, tmp_path, "A", CSV_ONE_CONTACT, TEMPLATE_CONTENT)
	campaign_b, _ = _build_ready_campaign(service, tmp_path, "B", CSV_TWO_CONTACTS, TEMPLATE_CONTENT)

	service.start_campaign(campaign_a.id, wait=True)

	batched = service.get_campaign_stats_batch([campaign_a.id, campaign_b.id])
	assert set(batched) == {campaign_a.id, campaign_b.id}
	for campaign_id in (campaign_a.id, campaign_b.id):
		single = service.get_campaign_stats(campaign_id)
		assert batched[campaign_id] == single

	stats_a = batched[campaign_a.id]
	assert stats_a.sent == 1
	assert stats_a.progress_fraction == 1.0
	assert stats_a.template_name == "Template A"

	subset = service.get_campaign_stats_batch([campaign_b.id])
	assert set(subset) == {campaign_b.id}

	empty = service.get_campaign_stats_batch([])
	assert empty == {}


def test_message_jobs_paginated(services, tmp_path):
	service, _ = services
	csv_three = "business_name,phone\nAcme,9876543210\nGlobex,9876543211\nInitech,9876543212\n"
	campaign, _ = _build_ready_campaign(service, tmp_path, "Page", csv_three, TEMPLATE_CONTENT)

	all_jobs = service.list_campaign_jobs(campaign.id)
	assert len(all_jobs) == 3
	ordered_ids = [job.id for job in all_jobs]
	assert ordered_ids == sorted(ordered_ids)  # deterministic ordering

	page_one = service.list_campaign_jobs(campaign.id, limit=2, offset=0)
	page_two = service.list_campaign_jobs(campaign.id, limit=2, offset=2)
	assert len(page_one) == 2
	assert len(page_two) == 1
	seen = [job.id for job in page_one + page_two]
	assert len(set(seen)) == 3  # no overlap, no loss

	beyond = service.list_campaign_jobs(campaign.id, limit=2, offset=4)
	assert beyond == []


def test_job_pagination_isolation(services, tmp_path):
	service, _ = services
	campaign_a, _ = _build_ready_campaign(service, tmp_path, "A", CSV_TWO_CONTACTS, TEMPLATE_CONTENT)
	campaign_b, _ = _build_ready_campaign(service, tmp_path, "B", CSV_ONE_CONTACT, TEMPLATE_CONTENT)

	assert len(service.list_campaign_jobs(campaign_a.id)) == 2
	assert len(service.list_campaign_jobs(campaign_b.id)) == 1

	overlap = [
		job
		for job in service.list_campaign_jobs(campaign_a.id, limit=10, offset=0)
		if job.campaign_id != campaign_a.id
	]
	assert overlap == []
