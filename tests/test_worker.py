from __future__ import annotations

from datetime import datetime, timezone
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
        template_service=TemplateService(TemplateRepository(session_factory)),
    )
    return service, session_factory


def _build_queued_campaign(service, tmp_path, name: str, csv_content: str, template_content: str):
    campaign = service.create_campaign(name)
    service.import_contacts(campaign.id, _write_csv(tmp_path, f"{name}.csv", csv_content))
    template = service._template_service.create_template(f"Template {name}", template_content)
    service.update_campaign(campaign.id, template_id=template.id, status=CampaignStatus.READY)
    return campaign, template


def _make_worker(session_factory, connector):
    return CampaignWorker(
        connector=connector,
        message_repository=MessageRepository(session_factory),
        campaign_repository=CampaignRepository(session_factory),
    )


class _RaisingConnector(MockConnector):
    def __init__(self, raise_on) -> None:
        super().__init__()
        self._raise_on = set(raise_on)

    def send_message(self, phone_number: str, message: str):
        if phone_number in self._raise_on:
            raise RuntimeError("boom")
        return super().send_message(phone_number, message)


def test_basic_successful_processing(services, tmp_path):
    service, session_factory = services
    campaign, _ = _build_queued_campaign(
        service,
        tmp_path,
        "Basic",
        "business_name,phone\nABC,9876543210\n",
        "Hi {{business_name}}",
    )
    connector = MockConnector()
    run = _make_worker(session_factory, connector).process_pending_jobs(campaign.id)

    assert run.campaign_found is True
    assert run.processed == 1
    assert run.sent == 1
    assert run.failed == 0
    assert len(connector.calls) == 1

    job = MessageRepository(session_factory).list_by_campaign(campaign.id)[0]
    assert job.status == MessageStatus.SENT
    assert job.sent_at is not None
    assert job.attempt_count == 1
    assert job.error_message is None


def test_multiple_jobs_processed(services, tmp_path):
    service, session_factory = services
    campaign, _ = _build_queued_campaign(
        service,
        tmp_path,
        "Multi",
        "business_name,phone\nAlpha,9876543210\nBeta,9876543211\nGamma,9876543212\n",
        "Hi {{business_name}}",
    )
    connector = MockConnector()
    run = _make_worker(session_factory, connector).process_pending_jobs(campaign.id)

    assert run.sent == 3
    assert run.failed == 0
    assert len(connector.calls) == 3
    assert connector.sent_count == 3
    jobs = MessageRepository(session_factory).list_by_campaign(campaign.id)
    assert all(job.status == MessageStatus.SENT for job in jobs)


def test_failed_send_marks_job_failed(services, tmp_path):
    service, session_factory = services
    campaign, _ = _build_queued_campaign(
        service,
        tmp_path,
        "Fails",
        "business_name,phone\nABC,9876543210\n",
        "Hi {{business_name}}",
    )
    connector = MockConnector(fail_all=True)
    run = _make_worker(session_factory, connector).process_pending_jobs(campaign.id)

    assert run.failed == 1
    assert run.sent == 0

    job = MessageRepository(session_factory).list_by_campaign(campaign.id)[0]
    assert job.status == MessageStatus.FAILED
    assert job.attempt_count == 1
    assert job.sent_at is None
    assert "Simulated failure" in (job.error_message or "")


def test_failure_isolation_continues_processing(services, tmp_path):
    service, session_factory = services
    campaign, _ = _build_queued_campaign(
        service,
        tmp_path,
        "Isolation",
        "business_name,phone\nAlpha,9876543210\nBeta,9876543211\nGamma,9876543212\n",
        "Hi {{business_name}}",
    )
    connector = MockConnector(fail_on=["+919876543211"])
    run = _make_worker(session_factory, connector).process_pending_jobs(campaign.id)

    assert run.processed == 3
    assert run.sent == 2
    assert run.failed == 1
    assert len(connector.calls) == 3

    jobs = {job.phone: job.status for job in MessageRepository(session_factory).list_by_campaign(campaign.id)}
    assert jobs["+919876543210"] == MessageStatus.SENT
    assert jobs["+919876543211"] == MessageStatus.FAILED
    assert jobs["+919876543212"] == MessageStatus.SENT


def test_connector_exception_marks_failed_and_continues(services, tmp_path):
    service, session_factory = services
    campaign, _ = _build_queued_campaign(
        service,
        tmp_path,
        "Raises",
        "business_name,phone\nAlpha,9876543210\nBeta,9876543211\n",
        "Hi {{business_name}}",
    )
    connector = _RaisingConnector(raise_on=["+919876543210"])
    run = _make_worker(session_factory, connector).process_pending_jobs(campaign.id)

    assert run.processed == 2
    assert run.sent == 1
    assert run.failed == 1

    jobs = {job.phone: job for job in MessageRepository(session_factory).list_by_campaign(campaign.id)}
    assert jobs["+919876543210"].status == MessageStatus.FAILED
    assert "RuntimeError: boom" in (jobs["+919876543210"].error_message or "")
    assert jobs["+919876543211"].status == MessageStatus.SENT


def test_sent_jobs_are_never_resent(services, tmp_path):
    service, session_factory = services
    campaign, _ = _build_queued_campaign(
        service,
        tmp_path,
        "NoResend",
        "business_name,phone\nABC,9876543210\n",
        "Hi {{business_name}}",
    )
    message_repo = MessageRepository(session_factory)
    job = message_repo.list_by_campaign(campaign.id)[0]
    message_repo.update(
        job.id,
        status=MessageStatus.SENT,
        sent_at=datetime.now(timezone.utc),
        error_message=None,
    )

    connector = MockConnector()
    run = _make_worker(session_factory, connector).process_pending_jobs(campaign.id)

    assert run.processed == 0
    assert run.sent == 0
    assert connector.calls == []


def test_rerunning_worker_does_not_resend(services, tmp_path):
    service, session_factory = services
    campaign, _ = _build_queued_campaign(
        service,
        tmp_path,
        "Rerun",
        "business_name,phone\nAlpha,9876543210\nBeta,9876543211\n",
        "Hi {{business_name}}",
    )
    connector = MockConnector()
    worker = _make_worker(session_factory, connector)

    first = worker.process_pending_jobs(campaign.id)
    second = worker.process_pending_jobs(campaign.id)

    assert first.sent == 2
    assert second.processed == 0
    assert second.sent == 0
    assert len(connector.calls) == 2


def test_campaign_isolation_between_campaigns(services, tmp_path):
    service, session_factory = services
    campaign_a, _ = _build_queued_campaign(
        service,
        tmp_path,
        "WrkIsoA",
        "business_name,phone\nA Store,9876543210\n",
        "Msg {{business_name}}",
    )
    campaign_b, _ = _build_queued_campaign(
        service,
        tmp_path,
        "WrkIsoB",
        "business_name,phone\nB Store,9876543211\n",
        "Msg {{business_name}}",
    )
    connector = MockConnector()
    run = _make_worker(session_factory, connector).process_pending_jobs(campaign_a.id)

    assert run.sent == 1
    assert connector.sent_phone_numbers == ["+919876543210"]

    jobs_b = MessageRepository(session_factory).list_by_campaign(campaign_b.id)
    assert len(jobs_b) == 1
    assert jobs_b[0].status == MessageStatus.PENDING

    campaign_b_reloaded = CampaignRepository(session_factory).get_by_id(campaign_b.id)
    assert campaign_b_reloaded.status == CampaignStatus.READY


def test_worker_starts_and_completes_campaign(services, tmp_path):
    service, session_factory = services
    campaign, _ = _build_queued_campaign(
        service,
        tmp_path,
        "Complete",
        "business_name,phone\nABC,9876543210\n",
        "Hi {{business_name}}",
    )
    assert service.get_campaign(campaign.id).status == CampaignStatus.READY

    connector = MockConnector()
    run = _make_worker(session_factory, connector).process_pending_jobs(campaign.id)

    assert run.campaign_status == CampaignStatus.COMPLETED
    reloaded = CampaignRepository(session_factory).get_by_id(campaign.id)
    assert reloaded.status == CampaignStatus.COMPLETED
    assert reloaded.started_at is not None
    assert reloaded.completed_at is not None


def test_paused_campaign_is_not_processed(services, tmp_path):
    service, session_factory = services
    campaign, _ = _build_queued_campaign(
        service,
        tmp_path,
        "Paused",
        "business_name,phone\nABC,9876543210\n",
        "Hi {{business_name}}",
    )
    service.update_campaign(campaign.id, status=CampaignStatus.RUNNING)
    service.update_campaign(campaign.id, status=CampaignStatus.PAUSED)

    connector = MockConnector()
    run = _make_worker(session_factory, connector).process_pending_jobs(campaign.id)

    assert run.processed == 0
    assert run.sent == 0
    assert run.skipped == 1
    assert connector.calls == []
    assert MessageRepository(session_factory).list_by_campaign(campaign.id)[0].status == MessageStatus.PENDING


def test_stopped_campaign_is_not_processed(services, tmp_path):
    service, session_factory = services
    campaign, _ = _build_queued_campaign(
        service,
        tmp_path,
        "Stopped",
        "business_name,phone\nABC,9876543210\n",
        "Hi {{business_name}}",
    )
    service.update_campaign(campaign.id, status=CampaignStatus.STOPPED)

    connector = MockConnector()
    run = _make_worker(session_factory, connector).process_pending_jobs(campaign.id)

    assert run.processed == 0
    assert run.skipped == 1
    assert connector.calls == []


def test_missing_campaign_returns_not_found(services):
    service, session_factory = services
    connector = MockConnector()
    run = _make_worker(session_factory, connector).process_pending_jobs(9999)

    assert run.campaign_found is False
    assert run.campaign_status is None
    assert run.processed == 0
    assert connector.calls == []
