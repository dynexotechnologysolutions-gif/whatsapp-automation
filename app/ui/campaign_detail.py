from __future__ import annotations

import streamlit as st

from app.config import load_settings
from app.messaging.factory import create_connector
from app.models import CampaignStatus
from app.services.campaign_service import CampaignService
from app.ui.components.connector_status import (
	is_simulation_mode,
	render_connector_status,
)
from app.ui.components.progress import ProgressData, render_progress
from app.ui.components.status_badge import render_status_badge

_PAGE_SIZE = 50


def _sending_ready() -> bool:
	"""True when the selected connector can send (mock always, WhatsApp when connected)."""
	return create_connector(load_settings()).is_connected()


def _fmt(value: object) -> str:
	if value is None:
		return "—"
	return str(value)


def _confirm(key: str, message: str, confirm_label: str) -> bool:
	"""Two-step inline confirmation stored in session state.

	Returns True only on the confirming click; False shows the message again,
	and None means the confirm step was not requested yet.
	"""
	session = st.session_state
	if session.get(key):
		st.warning(message)
		col_confirm, col_cancel = st.columns([1, 1])
		if col_confirm.button(confirm_label, type="primary", key=f"{key}_confirm"):
			session[key] = False
			return True
		if col_cancel.button("Cancel", key=f"{key}_cancel"):
			session[key] = False
			st.rerun()
		return False
	return None


def _render_action_controls(service: CampaignService, campaign_id: int, status: CampaignStatus) -> None:
	"""Render the state-machine controls available for the campaign status."""
	st.divider()
	st.subheader("Actions")

	try:
		if status == CampaignStatus.DRAFT:
			st.caption("Queue this campaign to generate its message jobs before sending.")
			if st.button("Ready — generate message jobs", type="primary"):
				service.queue_campaign(campaign_id)
				st.rerun()

		elif status == CampaignStatus.READY:
			if not _sending_ready():
				st.warning("Connect WhatsApp on the Settings page before sending.")
			else:
				st.caption("Start sends the queued message jobs in the background.")
				if st.button("Start campaign", type="primary"):
					service.start_campaign(campaign_id)
					st.success("Campaign started in the background.")
					st.rerun()
			if st.button("Stop campaign"):
				st.session_state[f"confirm_stop_{campaign_id}"] = True
				st.rerun()

		elif status == CampaignStatus.RUNNING:
			st.caption("Campaign is processing in the background; you can pause or stop it between jobs.")
			col_pause, col_stop = st.columns(2)
			if col_pause.button("Pause"):
				service.pause_campaign(campaign_id)
				st.rerun()
			if col_stop.button("Stop"):
				st.session_state[f"confirm_stop_{campaign_id}"] = True
				st.rerun()

		elif status == CampaignStatus.PAUSED:
			if not _sending_ready():
				st.warning("Connect WhatsApp on the Settings page before sending.")
			else:
				st.caption("Paused. Resume continues the remaining pending jobs.")
				if st.button("Resume", type="primary"):
					service.resume_campaign(campaign_id)
					st.rerun()
			if st.button("Stop"):
				st.session_state[f"confirm_stop_{campaign_id}"] = True
				st.rerun()

		elif status == CampaignStatus.STOPPED:
			st.caption("Stopped. Ready re-queues this campaign; already-sent jobs are never re-sent.")
			if st.button("Ready — re-queue", type="primary"):
				service.queue_campaign(campaign_id)
				st.rerun()

		elif status == CampaignStatus.COMPLETED:
			st.info("This campaign is complete. No further actions are available.")
	except ValueError as exc:
		st.error(str(exc))

	if _confirm(f"confirm_stop_{campaign_id}", "Stopping keeps all unsent jobs for later; sent jobs are never re-sent.", "Confirm stop"):
		try:
			service.stop_campaign(campaign_id)
			st.success("Campaign stopped.")
			st.rerun()
		except ValueError as exc:
			st.error(str(exc))


def render_campaign_detail(service: CampaignService, campaign_id: int) -> None:
	campaign = service.get_campaign(campaign_id)
	if campaign is None:
		st.error("Campaign not found.")
		return

	if st.button("← Back to campaigns"):
		st.session_state.pop("selected_campaign_id", None)
		st.rerun()

	st.title(campaign.name)
	render_connector_status(load_settings())
	top = st.columns([2, 1, 1])
	top[0].caption(f"{campaign.category or 'Uncategorized'} • {campaign.description or ''}")
	top[1].markdown("")
	render_status_badge(campaign.status)
	top[2].caption(f"Updated {_fmt(campaign.updated_at)}")

	st.write("")
	meta = st.columns(4)
	meta[0].metric("Status", campaign.status.value)
	meta[0].caption(f"Created {_fmt(campaign.created_at)}")
	meta[1].metric("Started", _fmt(campaign.started_at))
	meta[2].metric("Completed", _fmt(campaign.completed_at))
	meta[3].metric("Template", campaign.template.name if campaign.template else "None")

	stats = service.get_campaign_stats(campaign_id)
	if stats is None:
		st.info("Stats are unavailable for this campaign.")
		return

	metric_row = st.columns(5)
	metric_row[0].metric("Contacts", stats.contact_count)
	metric_row[1].metric("Total jobs", stats.total_jobs)
	sent_label = (
		"Sent — SIMULATED (no real WhatsApp delivery)"
		if is_simulation_mode(load_settings())
		else "Sent — Submitted to WhatsApp Web"
	)
	metric_row[2].metric(sent_label, stats.sent)
	metric_row[3].metric("Failed", stats.failed)
	metric_row[4].metric("Pending", stats.pending_work)

	progress = ProgressData(
		total=stats.total_jobs,
		pending=stats.pending_work,
		sent=stats.sent,
		failed=stats.failed,
		skipped=stats.skipped,
		cancelled=stats.cancelled,
	)
	render_progress(progress, label=f"Progress ({stats.progress_fraction * 100:.0f}%)")

	_render_action_controls(service, campaign_id, campaign.status)

	job_total = stats.total_jobs
	if job_total:
		st.subheader(f"Message jobs ({job_total})")
		page = st.number_input("Page", min_value=1, value=1, step=1, key=f"jobs_page_{campaign_id}")
		total_pages = max(1, (job_total + _PAGE_SIZE - 1) // _PAGE_SIZE)
		page = min(int(page), total_pages)
		offset = (page - 1) * _PAGE_SIZE
		page_jobs = service.list_campaign_jobs(campaign_id, limit=_PAGE_SIZE, offset=offset)
		rows = [
			{
				"Business": (job.contact.business_name if job.contact else "—"),
				"Phone": job.phone,
				"Status": job.status.value,
				"Attempts": job.attempt_count,
				"Error": job.error_message or "",
				"Sent at": _fmt(job.sent_at),
			}
			for job in page_jobs
		]
		st.caption(f"Page {page} of {total_pages}")
		st.dataframe(rows, use_container_width=True, hide_index=True)
		if stats.failed:
			st.caption(
				"FAILED may mean the message failed to send OR that submission status is unknown "
				"(send timed out). Verify before re-sending to avoid duplicate messages."
			)

	contacts = service.get_campaign_contacts(campaign_id)
	if contacts:
		st.subheader(f"Contacts ({len(contacts)})")
		contact_rows = [
			{
				"Business": contact.business_name,
				"Phone": contact.phone,
				"City": contact.city or "",
				"Website": contact.website or "",
			}
			for contact in contacts
		]
		st.dataframe(contact_rows, use_container_width=True, hide_index=True)
