from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from app.core.campaign_manager import validate_transition
from app.messaging.base import MessagingConnector, SendResult, DeliveryState
from app.models import CampaignStatus, MessageStatus
from app.repositories.campaign_repository import CampaignRepository
from app.repositories.message_repository import MessageRepository
from app.utils.logger import get_logger

logger = get_logger("app.worker.campaign_worker")

# Bounded slice for the interruptible pacing wait. The rate limiter polls the
# shared stop_event (and re-reads campaign status) every slice so a Pause/Stop
# or graceful shutdown is honoured within this bound instead of blocking for
# the full min-send-interval.
_PACING_POLL_S = 0.2

# Phase 12: campaign-level (not per-message) failure markers. When a send
# fails because the WhatsApp session/connection is gone, the worker stops the
# pass and leaves the remaining jobs PENDING instead of failing them all.
_CONNECTION_LOST_MARKERS = (
	"WhatsApp session lost",
	"WhatsApp session not connected",
	"Browser session lost",
	"shutting down",
	"Connection attempt timed out",
)


def _is_connection_lost(result: SendResult) -> bool:
	"""True when a send failure reflects a lost WhatsApp session/connection.

	These failures mean the browser/session is gone or unreachable, so
	continuing to attempt the remaining jobs would only fail them one by one.
	The worker stops and keeps them PENDING for a later Resume.
	"""
	error = (result.error or "").lower()
	return any(marker.lower() in error for marker in _CONNECTION_LOST_MARKERS)


def _utcnow() -> datetime:
	return datetime.now(timezone.utc)


@dataclass(slots=True)
class WorkerRun:
	"""Outcome of one ``process_pending_jobs`` pass for a campaign."""

	campaign_id: int
	campaign_found: bool
	processed: int
	sent: int
	failed: int
	skipped: int
	campaign_status: CampaignStatus | None


class CampaignWorker:
	"""Process a campaign's PENDING MessageJobs through a MessagingConnector.

	The worker depends only on the ``MessagingConnector`` interface and the
	repositories. It never re-renders templates: it sends the snapshot stored
	in each ``MessageJob.message``, keeping the exact text that was queued in
	Phase 5. Jobs that are already SENT are never re-sent (idempotency), and
	one failing send never stops the remaining jobs (isolation).
	"""

	def __init__(
		self,
		connector: MessagingConnector,
		message_repository: MessageRepository | None = None,
		campaign_repository: CampaignRepository | None = None,
		delay_between_sends: float = 0.0,
		stop_event: threading.Event | None = None,
		*,
		rate_limit_enabled: bool = False,
		min_send_interval_seconds: float = 0.0,
	) -> None:
		self._connector = connector
		self._message_repository = message_repository or MessageRepository()
		self._campaign_repository = campaign_repository or CampaignRepository()
		self._delay_between_sends = max(0.0, float(delay_between_sends))
		self._stop_event = stop_event or threading.Event()
		self._rate_limit_enabled = bool(rate_limit_enabled)
		self._min_send_interval_seconds = max(0.0, float(min_send_interval_seconds))
		# Monotonic timestamp (seconds) of the next permitted send attempt.
		self._next_send_at = 0.0

	def _wait_for_min_send_interval(self, campaign_id: int) -> bool:
		"""Interruptibly wait until the next outbound send attempt is allowed.

		Pacing is a minimum interval between send attempts measured with
		``time.monotonic()`` so it is immune to wall-clock changes. The wait is
		cooperative: it polls the worker's shared ``stop_event`` and re-reads
		the campaign status (Phase 11.4 style) so a stop/shutdown signal or a
		Pause/Stop transition interrupts the pacing promptly instead of
		blocking for the full interval. Returns True when the interval elapsed
		with the campaign still RUNNING, False when interrupted.
		"""
		now = time.monotonic()
		remaining = self._next_send_at - now
		if remaining <= 0:
			return True
		deadline = now + remaining
		while True:
			if self._stop_event.is_set():
				logger.info("rate_limit.interrupted stop")
				return False
			current = self._campaign_repository.get_by_id(campaign_id)
			if current is None or current.status != CampaignStatus.RUNNING:
				logger.info("rate_limit.interrupted status")
				return False
			wait_left = deadline - time.monotonic()
			if wait_left <= 0:
				return True
			self._stop_event.wait(min(wait_left, _PACING_POLL_S))

	def process_pending_jobs(self, campaign_id: int) -> WorkerRun:
		"""Send every PENDING job of ``campaign_id`` and return a per-pass summary.

		Campaign state interaction uses the Phase 5 state machine:
		  - READY -> RUNNING (the worker starts a queued campaign).
		  - RUNNING -> COMPLETED once no PENDING/QUEUED/SENDING jobs remain.
		  - PAUSED / STOPPED / COMPLETED campaigns are not processed.

		The campaign's persisted state is re-read between every job, so a
		Pause/Stop triggered while a pass is running is honoured on the next
		job boundary and the remaining jobs stay PENDING.
		"""
		campaign = self._campaign_repository.get_by_id(campaign_id)
		if campaign is None:
			return WorkerRun(
				campaign_id=campaign_id,
				campaign_found=False,
				processed=0,
				sent=0,
				failed=0,
				skipped=0,
				campaign_status=None,
			)

		status = campaign.status
		if status == CampaignStatus.READY:
			validate_transition(status, CampaignStatus.RUNNING)
			self._campaign_repository.update(
				campaign_id,
				status=CampaignStatus.RUNNING,
				started_at=_utcnow(),
			)
			status = CampaignStatus.RUNNING

		if status != CampaignStatus.RUNNING:
			pending = self._message_repository.count_by_status(MessageStatus.PENDING, campaign_id)
			return WorkerRun(
				campaign_id=campaign_id,
				campaign_found=True,
				processed=0,
				sent=0,
				failed=0,
				skipped=pending,
				campaign_status=status,
			)

		jobs = self._message_repository.list_by_status(campaign_id, MessageStatus.PENDING)
		logger.info(
			"campaign.worker.pass_started campaign_id=%d jobs=%d status=%s",
			campaign_id,
			len(jobs),
			status.value,
		)

		processed = sent = failed = 0
		for job in jobs:
			# Cooperative shutdown boundary: a stop signal prevents new jobs
			# from starting, but an in-flight send (and its DeliveryState
			# outcome) always runs to completion. Remaining jobs are reported
			# as skipped so the caller can resume them later. The campaign's
			# persisted status is left for the state machine / recovery to
			# resolve (a stopped-while-RUNNING campaign is recovered to PAUSED
			# on the next start by Phase 11.4 recover_stale_campaigns).
			if self._stop_event.is_set():
				return WorkerRun(
					campaign_id=campaign_id,
					campaign_found=True,
					processed=processed,
					sent=sent,
					failed=failed,
					skipped=len(jobs) - processed,
					campaign_status=status,
				)

			current = self._campaign_repository.get_by_id(campaign_id)
			if current is None or current.status != CampaignStatus.RUNNING:
				return WorkerRun(
					campaign_id=campaign_id,
					campaign_found=True,
					processed=processed,
					sent=sent,
					failed=failed,
					skipped=len(jobs) - processed,
					campaign_status=current.status if current else status,
				)

			# OPT-IN pacing: enforce the minimum interval between outbound send
			# attempts. The first send never waits; later sends wait only the
			# time still needed since the previous attempt, computed with
			# monotonic time. A stop/shutdown/pause interrupts the wait.
			if self._rate_limit_enabled and self._min_send_interval_seconds > 0:
				if not self._wait_for_min_send_interval(campaign_id):
					return WorkerRun(
						campaign_id=campaign_id,
						campaign_found=True,
						processed=processed,
						sent=sent,
						failed=failed,
						skipped=len(jobs) - processed,
						campaign_status=status,
					)
				self._next_send_at = time.monotonic() + self._min_send_interval_seconds

			processed += 1
			try:
				self._message_repository.update(
					job.id,
					status=MessageStatus.SENDING,
					attempt_count=job.attempt_count + 1,
				)
			except Exception as exc:
				# A failing store write must never silently kill the worker
				# thread (Phase 12): abort the pass gracefully instead.
				logger.exception(
					"Campaign %d: could not mark job %d SENDING; aborting pass: %s",
					campaign_id,
					job.id,
					exc,
				)
				return WorkerRun(
					campaign_id=campaign_id,
					campaign_found=True,
					processed=processed,
					sent=sent,
					failed=failed,
					skipped=len(jobs) - processed,
					campaign_status=status,
				)

			try:
				result = self._connector.send_message(job.phone, job.message)
			except Exception as exc:
				result = SendResult(success=False, error=f"{type(exc).__name__}: {exc}")

			if result.success:
				try:
					self._message_repository.update(
						job.id,
						status=MessageStatus.SENT,
						sent_at=_utcnow(),
						error_message=None,
					)
				except Exception as exc:
					logger.exception(
						"Campaign %d: could not mark job %d SENT; aborting pass: %s",
						campaign_id,
						job.id,
						exc,
					)
					return WorkerRun(
						campaign_id=campaign_id,
						campaign_found=True,
						processed=processed,
						sent=sent,
						failed=failed,
						skipped=len(jobs) - processed,
						campaign_status=status,
					)
				sent += 1
			else:
				# Phase 12: a lost WhatsApp session/connection stops the pass.
				# The in-flight job is FAILED (ambiguous; never auto-retried);
				# remaining jobs stay PENDING so the user can resume after
				# reconnecting. Pausing the campaign makes Resume re-kick the
				# worker (a RUNNING campaign is not re-kicked by design).
				if _is_connection_lost(result):
					try:
						self._message_repository.update(
							job.id,
							status=MessageStatus.FAILED,
							error_message=f"AMBIGUOUS: {result.error}",
						)
					except Exception as exc:
						logger.exception(
							"Campaign %d: could not record job %d failure; aborting pass: %s",
							campaign_id,
							job.id,
							exc,
						)
						return WorkerRun(
							campaign_id=campaign_id,
							campaign_found=True,
							processed=processed,
							sent=sent,
							failed=failed,
							skipped=len(jobs) - processed,
							campaign_status=status,
						)
					failed += 1
					current = self._campaign_repository.get_by_id(campaign_id)
					if current is not None and current.status == CampaignStatus.RUNNING:
						validate_transition(CampaignStatus.RUNNING, CampaignStatus.PAUSED)
						self._campaign_repository.update(campaign_id, status=CampaignStatus.PAUSED)
					logger.warning(
						"campaign.worker.connection_lost campaign_id=%d job_id=%d remaining_pending=%d",
						campaign_id,
						job.id,
						len(jobs) - processed,
					)
					return WorkerRun(
						campaign_id=campaign_id,
						campaign_found=True,
						processed=processed,
						sent=sent,
						failed=failed,
						skipped=len(jobs) - processed,
						campaign_status=CampaignStatus.PAUSED,
					)
				if result.delivery_state == DeliveryState.UNKNOWN:
					# Log uncertainty, don't mark as FAILED to prevent automatic retry
					logger.warning("Job %d status UNKNOWN: %s", job.id, result.error)
					try:
						self._message_repository.update(
							job.id,
							status=MessageStatus.FAILED,
							error_message=f"AMBIGUOUS: {result.error}",
						)
					except Exception as exc:
						logger.exception(
							"Campaign %d: could not record job %d status; aborting pass: %s",
							campaign_id,
							job.id,
							exc,
						)
						return WorkerRun(
							campaign_id=campaign_id,
							campaign_found=True,
							processed=processed,
							sent=sent,
							failed=failed,
							skipped=len(jobs) - processed,
							campaign_status=status,
						)
					failed += 1
				else:
					try:
						self._message_repository.update(
							job.id,
							status=MessageStatus.FAILED,
							error_message=result.error or "Send failed",
						)
					except Exception as exc:
						logger.exception(
							"Campaign %d: could not record job %d failure; aborting pass: %s",
							campaign_id,
							job.id,
							exc,
						)
						return WorkerRun(
							campaign_id=campaign_id,
							campaign_found=True,
							processed=processed,
							sent=sent,
							failed=failed,
							skipped=len(jobs) - processed,
							campaign_status=status,
						)
					failed += 1

			if (
				not self._rate_limit_enabled
				and self._delay_between_sends > 0
				and len(jobs) > processed
			):
				time.sleep(self._delay_between_sends)

		try:
			final_status = status
			persisted = self._campaign_repository.get_by_id(campaign_id)
			if (
				persisted is not None
				and persisted.status == CampaignStatus.RUNNING
				and self._message_repository.count_pending_work(campaign_id) == 0
			):
				validate_transition(persisted.status, CampaignStatus.COMPLETED)
				self._campaign_repository.update(
					campaign_id,
					status=CampaignStatus.COMPLETED,
					completed_at=_utcnow(),
				)
				final_status = CampaignStatus.COMPLETED
		except Exception as exc:
			# Never let a completion bookkeeping failure kill the worker thread.
			logger.exception(
				"Campaign %d: completion bookkeeping failed; leaving status as-is: %s",
				campaign_id,
				exc,
			)
			final_status = self._campaign_repository.get_by_id(campaign_id)
			final_status = final_status.status if final_status is not None else status

		logger.info(
			"campaign.worker.pass_completed campaign_id=%d processed=%d sent=%d failed=%d status=%s",
			campaign_id,
			processed,
			sent,
			failed,
			final_status.value,
		)
		return WorkerRun(
			campaign_id=campaign_id,
			campaign_found=True,
			processed=processed,
			sent=sent,
			failed=failed,
			skipped=0,
			campaign_status=final_status,
		)
