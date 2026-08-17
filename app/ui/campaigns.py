from __future__ import annotations

import streamlit as st

from app.config import load_settings
from app.messaging.factory import create_connector
from app.models import CampaignStatus
from app.services.campaign_service import CampaignService
from app.ui.campaign_create import render_campaign_wizard
from app.ui.campaign_detail import render_campaign_detail
from app.ui.components.connector_status import render_connector_status
from app.ui.components.progress import ProgressData, render_progress
from app.ui.components.status_badge import render_status_badge


def _get_campaign_service() -> CampaignService:
	settings = load_settings()
	return CampaignService(
		connector=create_connector(settings),
		delay_between_sends=settings.whatsapp_send_delay_seconds,
	)


def _sending_ready() -> bool:
	"""True when the selected connector can send (mock always, WhatsApp when connected)."""
	return create_connector(load_settings()).is_connected()


def _reset_wizard_state() -> None:
	for key in [
		"phase4_mode",
		"phase4_step",
		"phase4_campaign_id",
		"phase4_uploaded_csv_bytes",
		"phase4_uploaded_csv_name",
		"phase4_csv_preview",
		"phase4_selected_template_id",
		"phase4_import_result",
		"phase4_preview_results",
		"phase4_preview_sample_size",
	]:
		st.session_state.pop(key, None)


def _start_new_campaign_flow() -> None:
	_reset_wizard_state()
	st.session_state["phase4_mode"] = "wizard"
	st.session_state["phase4_step"] = 1
	st.session_state["phase4_campaign_id"] = None


def _open_existing_campaign(campaign_id: int) -> None:
	_reset_wizard_state()
	st.session_state["phase4_mode"] = "wizard"
	st.session_state["phase4_step"] = 1
	st.session_state["phase4_campaign_id"] = campaign_id


def _open_campaign_detail(campaign_id: int) -> None:
	_reset_wizard_state()
	st.session_state.pop("phase4_mode", None)
	st.session_state["selected_campaign_id"] = campaign_id


def _quick_action_label(status: CampaignStatus) -> str | None:
	return {
		CampaignStatus.DRAFT: "Ready",
		CampaignStatus.READY: "Start",
		CampaignStatus.RUNNING: "Pause",
		CampaignStatus.PAUSED: "Resume",
		CampaignStatus.STOPPED: "Ready",
		CampaignStatus.COMPLETED: None,
	}.get(status)


def _execute_quick_action(service: CampaignService, campaign_id: int, status: CampaignStatus) -> None:
	if status in (CampaignStatus.READY, CampaignStatus.PAUSED):
		if not _sending_ready():
			raise ValueError("Connect WhatsApp on the Settings page before sending.")
	if status == CampaignStatus.DRAFT or status == CampaignStatus.STOPPED:
		service.queue_campaign(campaign_id)
	elif status == CampaignStatus.READY:
		service.start_campaign(campaign_id)
	elif status == CampaignStatus.RUNNING:
		service.pause_campaign(campaign_id)
	elif status == CampaignStatus.PAUSED:
		service.resume_campaign(campaign_id)


def render_campaigns_page() -> None:
	service = _get_campaign_service()

	if st.session_state.get("phase4_mode") == "wizard":
		render_campaign_wizard(service)
		return

	selected_id = st.session_state.get("selected_campaign_id")
	if selected_id is not None:
		render_campaign_detail(service, selected_id)
		return

	st.title("Campaigns")
	st.caption("Create and manage your campaign drafts.")

	render_connector_status(load_settings())

	left, right = st.columns([1, 3])
	with left:
		st.header("Campaigns")
	with right:
		if st.button("+ Create Campaign", type="primary"):
			_start_new_campaign_flow()
			st.rerun()

	st.divider()

	with st.spinner("Loading campaigns..."):
		summaries = service.get_campaign_summaries()

	if not summaries:
		st.info("No campaigns yet. Create your first campaign to get started.")
		if st.button("+ Create Campaign", key="create_campaign_empty"):
			_start_new_campaign_flow()
			st.rerun()
		return

	status_options = ["All"] + [status.value for status in CampaignStatus]
	filter_col, search_col = st.columns([1, 2])
	with filter_col:
		status_filter = st.selectbox("Filter by status", status_options, index=0)
	with search_col:
		search = st.text_input("Search campaigns", placeholder="Search by name...")

	filtered = summaries
	if status_filter != "All":
		filtered = [s for s in filtered if s.campaign.status.value == status_filter]
	if search.strip():
		needle = search.strip().lower()
		filtered = [
			s
			for s in filtered
			if needle in s.campaign.name.lower() or needle in (s.campaign.category or "").lower()
		]

	stats_map = service.get_campaign_stats_batch([s.campaign.id for s in filtered]) if filtered else {}

	for summary in filtered:
		card = st.container(border=True)
		with card:
			title_col, status_col, action_col, open_col = st.columns([3, 1, 1, 1])
			with title_col:
				st.markdown(f"**{summary.campaign.name}**")
				st.caption(
					f"{summary.campaign.category or 'Uncategorized'} • {summary.contact_count} contacts"
					f" • {summary.template_name or 'No template'}"
				)
			with status_col:
				render_status_badge(summary.campaign.status)
			with action_col:
				label = _quick_action_label(summary.campaign.status)
				if label and st.button(label, key=f"action_{summary.campaign.id}", use_container_width=True):
					try:
						_execute_quick_action(service, summary.campaign.id, summary.campaign.status)
						st.rerun()
					except ValueError as exc:
						st.error(str(exc))
			with open_col:
				if st.button("Open", key=f"open_{summary.campaign.id}", use_container_width=True):
					_open_campaign_detail(summary.campaign.id)
					st.rerun()

			stats = stats_map.get(summary.campaign.id)
			if stats:
				progress = ProgressData(
					total=stats.total_jobs,
					pending=stats.pending_work,
					sent=stats.sent,
					failed=stats.failed,
					skipped=stats.skipped,
					cancelled=stats.cancelled,
				)
				render_progress(
					progress,
					label=f"{stats.completed_count} of {stats.total_jobs} jobs" if stats.total_jobs else "No jobs yet",
				)

	st.caption(
		"DRAFT → Ready • READY → Start / Stop • RUNNING → Pause / Stop • "
		"PAUSED → Resume / Stop • STOPPED → Ready • COMPLETED → no further action"
	)
