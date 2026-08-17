from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone

from app.core.campaign_manager import validate_transition
from app.core.csv_manager import CSVImportResult
from app.core.message_generator import generate_message_snapshots
from app.core.template_renderer import TemplateRenderResult
from app.config import load_settings
from app.messaging.base import MessagingConnector
from app.messaging.factory import create_connector
from app.models import CampaignStatus, MessageStatus
from app.models.campaign import Campaign
from app.models.contact import Contact
from app.models.message_job import MessageJob
from app.models.template import Template
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.contact_repository import ContactRepository
from app.repositories.message_repository import MessageRepository
from app.repositories.template_repository import TemplateRepository
from app.services.csv_service import CSVService
from app.services.template_service import TemplateService
from app.utils.logger import get_logger
from app.worker.campaign_worker import CampaignWorker

logger = get_logger("app.services.campaign_service")

# Module-level registry of running campaign worker threads. These are daemon
# threads spawned by ``CampaignService._kick_worker``; tracking them here lets the
# centralized shutdown path (see ``app.lifecycle``) join them gracefully instead
# of abandoning them. The set and the stop event are shared across all
# CampaignService instances in the process so a single shutdown signal reaches
# every worker regardless of which service created it.
_worker_threads: set[threading.Thread] = set()
_worker_threads_lock = threading.Lock()
_worker_stop_event = threading.Event()

# Default bound for joining worker threads during shutdown.
_DEFAULT_WORKER_JOIN_TIMEOUT_S = 30.0

# Phase 12: startup campaign recovery must run exactly once per process.
# Streamlit re-executes the entry script on every rerun, so a guard living in
# the script would reset each rerun and pause RUNNING campaigns mid-pass
# (resetting their SENDING jobs), forcing a manual Resume after every message.
# Living in an imported, process-cached module makes the guard genuinely
# process-wide.
_stale_recovery_done = False


def recover_stale_campaigns_once() -> None:
	"""Recover crash-stale RUNNING campaigns exactly once per process."""
	global _stale_recovery_done
	if _stale_recovery_done:
		return
	CampaignService().recover_stale_campaigns()
	_stale_recovery_done = True


def stop_all_workers(timeout_s: float | None = None) -> int:
	"""Signal all live campaign worker threads to stop and join them.

	Cooperative: workers finish their current send, then exit at the next
	job boundary. Safe to call multiple times. Returns the number of worker
	threads still alive after the bounded join (0 == successful stop).
	"""
	timeout = timeout_s if timeout_s is not None else _DEFAULT_WORKER_JOIN_TIMEOUT_S
	_worker_stop_event.set()
	with _worker_threads_lock:
		threads = list(_worker_threads)
	for thread in threads:
		try:
			thread.join(timeout)
		except Exception:
			logger.exception("Error joining worker thread %s", thread.name)
	still_alive = 0
	with _worker_threads_lock:
		for thread in threads:
			if thread.is_alive():
				still_alive += 1
			else:
				_worker_threads.discard(thread)
	joined_count = len(threads) - still_alive
	logger.info("shutdown.worker_join joined=%d still_alive=%d", joined_count, still_alive)
	if still_alive:
		logger.warning("Worker threads still alive after %.1fs join timeout", timeout)
	# Clear the event so a later start_campaign can spawn fresh workers (e.g.
	# an app restart after a clean shutdown). Only safe to clear when every
	# worker actually stopped; otherwise leave it set so a stuck worker stays
	# stopped.
	if still_alive == 0:
		_worker_stop_event.clear()
	return still_alive


def _register_worker_thread(thread: threading.Thread) -> None:
	with _worker_threads_lock:
		_worker_threads.add(thread)


def _utcnow() -> datetime:
	return datetime.now(timezone.utc)


@dataclass(slots=True)
class CampaignSummary:
	campaign: Campaign
	contact_count: int
	template_name: str | None


@dataclass(slots=True)
class CampaignStats:
	"""Derived execution statistics for a single campaign.

	Progress is defined as the share of jobs no longer pending work:
	``progress_fraction = (total_jobs - pending_work) / total_jobs``,
	0.0 when there are no jobs yet.
	"""

	campaign_id: int
	contact_count: int
	template_name: str | None
	total_jobs: int
	pending_work: int
	sent: int
	failed: int
	skipped: int
	cancelled: int
	progress_fraction: float

	@property
	def completed_count(self) -> int:
		"""Jobs that reached a terminal state during sending."""
		return self.sent + self.failed


@dataclass(slots=True)
class DashboardMetrics:
	"""Aggregate figures shown on the dashboard."""

	campaign_total: int
	campaigns_by_status: dict[CampaignStatus, int]
	contact_total: int
	job_total: int
	jobs_by_status: dict[MessageStatus, int]

	@property
	def pending_work(self) -> int:
		return (
			self.jobs_by_status.get(MessageStatus.PENDING, 0)
			+ self.jobs_by_status.get(MessageStatus.QUEUED, 0)
			+ self.jobs_by_status.get(MessageStatus.SENDING, 0)
		)

	@property
	def sent(self) -> int:
		return self.jobs_by_status.get(MessageStatus.SENT, 0)

	@property
	def failed(self) -> int:
		return self.jobs_by_status.get(MessageStatus.FAILED, 0)


class CampaignService:
	def __init__(
		self,
		campaign_repository: CampaignRepository | None = None,
		contact_repository: ContactRepository | None = None,
		template_repository: TemplateRepository | None = None,
		message_repository: MessageRepository | None = None,
		csv_service: CSVService | None = None,
		template_service: TemplateService | None = None,
		worker: CampaignWorker | None = None,
		session_factory=None,
		connector: MessagingConnector | None = None,
		delay_between_sends: float = 0.0,
		rate_limit_enabled: bool | None = None,
		min_send_interval_seconds: float | None = None,
	) -> None:
		self._campaign_repository = campaign_repository or CampaignRepository()
		self._contact_repository = contact_repository or ContactRepository()
		self._template_repository = template_repository or TemplateRepository()
		self._message_repository = message_repository or MessageRepository()
		self._csv_service = csv_service or CSVService(self._contact_repository)
		self._template_service = template_service or TemplateService(
			self._template_repository,
			message_repository=self._message_repository,
			campaign_repository=self._campaign_repository,
		)
		self._session_factory = session_factory or self._message_repository.session_factory
		if rate_limit_enabled is None or min_send_interval_seconds is None:
			_settings = load_settings()
			if rate_limit_enabled is None:
				rate_limit_enabled = _settings.rate_limit_enabled
			if min_send_interval_seconds is None:
				min_send_interval_seconds = _settings.whatsapp_min_send_interval_seconds
		self._worker = worker or CampaignWorker(
			connector=connector or create_connector(load_settings()),
			message_repository=self._message_repository,
			campaign_repository=self._campaign_repository,
			delay_between_sends=delay_between_sends,
			stop_event=_worker_stop_event,
			rate_limit_enabled=rate_limit_enabled,
			min_send_interval_seconds=min_send_interval_seconds,
		)

	def list_campaigns(self) -> list[Campaign]:
		return self._campaign_repository.list()

	def get_campaign(self, campaign_id: int) -> Campaign | None:
		return self._campaign_repository.get_by_id(campaign_id)

	def get_campaign_by_name(self, name: str) -> Campaign | None:
		return self._campaign_repository.get_by_name(name.strip())

	def create_campaign(
		self,
		name: str,
		*,
		category: str | None = None,
		description: str | None = None,
		template_id: int | None = None,
	) -> Campaign:
		clean_name = name.strip()
		if not clean_name:
			raise ValueError("Please enter a campaign name.")

		existing = self.get_campaign_by_name(clean_name)
		if existing is not None:
			raise ValueError("Campaign name already exists.")

		campaign = Campaign(
			name=clean_name,
			category=category.strip() if category else None,
			description=description.strip() if description else None,
			status=CampaignStatus.DRAFT,
			template_id=template_id,
		)
		return self._campaign_repository.create(campaign)

	def update_campaign(
		self,
		campaign_id: int,
		*,
		name: str | None = None,
		category: str | None = None,
		description: str | None = None,
		template_id: int | None = None,
		status: CampaignStatus | None = None,
	) -> Campaign | None:
		campaign = self.get_campaign(campaign_id)
		if campaign is None:
			return None

		if status is not None:
			validate_transition(campaign.status, status)

		changes: dict[str, object] = {}
		if name is not None:
			clean_name = name.strip()
			if not clean_name:
				raise ValueError("Please enter a campaign name.")
			changes["name"] = clean_name
		if category is not None:
			changes["category"] = category.strip() if category else None
		if description is not None:
			changes["description"] = description.strip() if description else None
		if template_id is not None:
			changes["template_id"] = template_id

		if status is not None and status == CampaignStatus.READY and status != campaign.status:
			return self._queue_campaign(campaign_id, changes, template_id or campaign.template_id)

		if status is not None and status != campaign.status:
			changes["status"] = status
			if status == CampaignStatus.RUNNING and campaign.started_at is None:
				changes["started_at"] = _utcnow()
			if status == CampaignStatus.COMPLETED:
				changes["completed_at"] = _utcnow()

		if not changes:
			return self.get_campaign(campaign_id)

		return self._campaign_repository.update(campaign_id, **changes)

	def queue_campaign(self, campaign_id: int) -> Campaign | None:
		"""Transition a campaign to READY and generate its message jobs (idempotent)."""
		return self.update_campaign(campaign_id, status=CampaignStatus.READY)

	def get_message_job_count(self, campaign_id: int) -> int:
		return self._message_repository.count_by_campaign(campaign_id)

	def _validate_readiness(self, campaign_id: int, template_id: int | None) -> Template:
		if template_id is None:
			raise ValueError("Campaign must have a selected template before it can be queued.")

		template = self._template_service.get_template(template_id)
		if template is None:
			raise ValueError("The selected template no longer exists.")

		if self._contact_repository.count_by_campaign(campaign_id) <= 0:
			raise ValueError("Campaign must have at least one contact before it can be queued.")

		return template

	def _queue_campaign(
		self,
		campaign_id: int,
		changes: dict[str, object],
		template_id: int | None,
	) -> Campaign | None:
		template = self._validate_readiness(campaign_id, template_id)
		contacts = self._contact_repository.list_by_campaign(campaign_id)
		snapshots = generate_message_snapshots(template.content, contacts)

		failed = [snapshot for snapshot in snapshots if not snapshot.success]
		if failed:
			details = "; ".join(error for snapshot in failed for error in snapshot.errors)
			raise ValueError(
				f"Cannot queue campaign: {len(failed)} message(s) could not be rendered. {details}".rstrip()
			)

		changes["status"] = CampaignStatus.READY
		changes["template_id"] = template_id

		with self._session_factory() as session:
			try:
				self._campaign_repository.update(campaign_id, session=session, **changes)
				existing_contact_ids = self._message_repository.existing_contact_ids_by_campaign(
					campaign_id, session=session
				)
				new_jobs = [
					MessageJob(
						campaign_id=campaign_id,
						contact_id=snapshot.contact_id,
						template_id=template_id,
						phone=snapshot.phone,
						message=snapshot.message,
					)
					for snapshot in snapshots
					if snapshot.contact_id not in existing_contact_ids
				]
				self._message_repository.create_many(new_jobs, session=session)
				session.commit()
			except Exception:
				session.rollback()
				raise

		return self.get_campaign(campaign_id)

	def set_campaign_template(self, campaign_id: int, template_id: int | None) -> Campaign | None:
		return self._campaign_repository.update(campaign_id, template_id=template_id)

	def delete_campaign(self, campaign_id: int) -> bool:
		return self._campaign_repository.delete(campaign_id)

	def get_campaign_contacts(self, campaign_id: int) -> list[Contact]:
		return self._contact_repository.list_by_campaign(campaign_id)

	def list_campaign_jobs(
		self,
		campaign_id: int,
		*,
		limit: int | None = None,
		offset: int | None = None,
	) -> list[MessageJob]:
		"""Return a campaign's message jobs with optional pagination."""
		return self._message_repository.list_by_campaign(campaign_id, limit=limit, offset=offset)

	def get_campaign_contact_count(self, campaign_id: int) -> int:
		return self._contact_repository.count_by_campaign(campaign_id)

	def list_templates(self) -> list[Template]:
		return self._template_service.list_templates()

	def get_template(self, template_id: int) -> Template | None:
		return self._template_service.get_template(template_id)

	def validate_csv(self, campaign_id: int, source) -> CSVImportResult:
		return self._csv_service.validate_csv(source, campaign_id)

	def preview_csv(self, campaign_id: int, source) -> CSVImportResult:
		return self._csv_service.preview_csv(source, campaign_id)

	def import_contacts(self, campaign_id: int, source) -> CSVImportResult:
		return self._csv_service.import_csv(source, campaign_id)

	def preview_template(self, template_id: int, contact: Contact) -> TemplateRenderResult:
		return self._template_service.preview_template(template_id, contact)

	def preview_messages(self, campaign_id: int, template_id: int, sample_size: int = 10) -> list[TemplateRenderResult]:
		contacts = self.get_campaign_contacts(campaign_id)[:sample_size]
		return self._template_service.preview_many(template_id, contacts)

	def get_campaign_summary(self, campaign_id: int) -> CampaignSummary | None:
		campaign = self.get_campaign(campaign_id)
		if campaign is None:
			return None

		template_name = None
		if campaign.template_id is not None:
			template = self.get_template(campaign.template_id)
			template_name = template.name if template is not None else None

		return CampaignSummary(
			campaign=campaign,
			contact_count=self.get_campaign_contact_count(campaign_id),
			template_name=template_name,
		)

	def get_campaign_summaries(self) -> list[CampaignSummary]:
		"""Return summaries for every campaign with batched contact counts."""
		campaigns = self._campaign_repository.list()
		if not campaigns:
			return []

		counts = self._contact_repository.count_by_campaign_ids([campaign.id for campaign in campaigns])
		template_names = {
			template.id: template.name for template in self._template_repository.list()
		}

		return [
			CampaignSummary(
				campaign=campaign,
				contact_count=counts.get(campaign.id, 0),
				template_name=(
					template_names.get(campaign.template_id)
					if campaign.template_id is not None
					else None
				),
			)
			for campaign in campaigns
		]

	def recover_stale_campaigns(self) -> None:
		"""Recover campaigns that were left in a RUNNING state after an application crash."""
		campaigns = self._campaign_repository.get_running_campaigns()
		if not campaigns:
			return

		for campaign in campaigns:
			logger.info("Recovering stale campaign: %s (ID: %d)", campaign.name, campaign.id)
			self._message_repository.reset_sending_to_pending(campaign.id)
			self.update_campaign(campaign.id, status=CampaignStatus.PAUSED)
			logger.info("Campaign %d recovered and set to PAUSED", campaign.id)

	def get_campaign_stats(self, campaign_id: int) -> CampaignStats | None:
		"""Return execution statistics and progress for one campaign."""
		if self.get_campaign(campaign_id) is None:
			return None
		return self.get_campaign_stats_batch([campaign_id]).get(campaign_id)

	def get_campaign_stats_batch(self, campaign_ids: Sequence[int] | None = None) -> dict[int, CampaignStats]:
		"""Return statistics for many campaigns with a constant number of queries.

		A single grouped job-count query plus batched contact counts avoid the
		N+1 pattern the per-campaign variant would otherwise cause on list pages.
		"""
		campaigns = self._campaign_repository.list()
		if campaign_ids is not None:
			wanted = set(campaign_ids)
			campaigns = [campaign for campaign in campaigns if campaign.id in wanted]
		if not campaigns:
			return {}

		contact_counts = self._contact_repository.count_by_campaign_ids([c.id for c in campaigns])
		template_names = {t.id: t.name for t in self._template_repository.list()}
		grouped = self._message_repository.counts_by_status()

		stats: dict[int, CampaignStats] = {}
		for campaign in campaigns:
			counts = grouped.get(campaign.id, {})
			total_jobs = sum(counts.values())
			pending_work = (
				counts.get(MessageStatus.PENDING, 0)
				+ counts.get(MessageStatus.QUEUED, 0)
				+ counts.get(MessageStatus.SENDING, 0)
			)
			progress_fraction = (total_jobs - pending_work) / total_jobs if total_jobs else 0.0
			stats[campaign.id] = CampaignStats(
				campaign_id=campaign.id,
				contact_count=contact_counts.get(campaign.id, 0),
				template_name=(
					template_names.get(campaign.template_id)
					if campaign.template_id is not None
					else None
				),
				total_jobs=total_jobs,
				pending_work=pending_work,
				sent=counts.get(MessageStatus.SENT, 0),
				failed=counts.get(MessageStatus.FAILED, 0),
				skipped=counts.get(MessageStatus.SKIPPED, 0),
				cancelled=counts.get(MessageStatus.CANCELLED, 0),
				progress_fraction=progress_fraction,
			)
		return stats

	def get_dashboard_metrics(self) -> DashboardMetrics:
		"""Return aggregate figures for the dashboard from grouped queries."""
		job_counts: dict[MessageStatus, int] = {status: 0 for status in MessageStatus}
		for status_counts in self._message_repository.counts_by_status().values():
			for status, count in status_counts.items():
				job_counts[status] += count

		return DashboardMetrics(
			campaign_total=self._campaign_repository.count_total(),
			campaigns_by_status=self._campaign_repository.counts_by_status(),
			contact_total=self._contact_repository.count_total(),
			job_total=sum(job_counts.values()),
			jobs_by_status=job_counts,
		)

	def start_campaign(self, campaign_id: int, *, wait: bool = False) -> Campaign | None:
		"""Transition a READY campaign to RUNNING and kick off its worker.

		With ``wait=True`` the worker runs synchronously in the calling thread
		(test/CLI mode); the default spawns a daemon thread so the Streamlit
		page is never blocked by sending.
		"""
		return self._run_campaign(campaign_id, wait=wait)

	def resume_campaign(self, campaign_id: int, *, wait: bool = False) -> Campaign | None:
		"""Resume a PAUSED campaign (PAUSED -> RUNNING) and continue its jobs."""
		return self._run_campaign(campaign_id, wait=wait)

	def pause_campaign(self, campaign_id: int) -> Campaign | None:
		"""Pause a RUNNING campaign; the worker stops at the next job boundary."""
		return self.update_campaign(campaign_id, status=CampaignStatus.PAUSED)

	def stop_campaign(self, campaign_id: int) -> Campaign | None:
		"""Stop a campaign; it can later be re-queued back to READY."""
		return self.update_campaign(campaign_id, status=CampaignStatus.STOPPED)

	def _run_campaign(self, campaign_id: int, *, wait: bool) -> Campaign | None:
		campaign = self.get_campaign(campaign_id)
		if campaign is None:
			return None
		if campaign.status != CampaignStatus.RUNNING:
			updated = self.update_campaign(campaign_id, status=CampaignStatus.RUNNING)
			self._kick_worker(campaign_id, wait=wait)
			return updated
		return campaign

	def _kick_worker(self, campaign_id: int, *, wait: bool) -> None:
		"""Run the worker synchronously or on a daemon thread.

		Background threads are registered in the module-level
		``_worker_threads`` set so the centralized shutdown path can join them.
		"""
		if wait:
			self._worker.process_pending_jobs(campaign_id)
			return

		def _run_and_unregister() -> None:
			try:
				self._worker.process_pending_jobs(campaign_id)
			finally:
				with _worker_threads_lock:
					_worker_threads.discard(threading.current_thread())

		thread = threading.Thread(
			target=_run_and_unregister,
			name=f"campaign-worker-{campaign_id}",
			daemon=True,
		)
		_register_worker_thread(thread)
		thread.start()