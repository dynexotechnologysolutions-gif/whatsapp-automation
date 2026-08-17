from __future__ import annotations

import streamlit as st

from app.config import load_settings
from app.messaging.factory import create_connector
from app.models import CampaignStatus
from app.services.campaign_service import CampaignService
from app.ui.components.connector_status import render_connector_status
from app.ui.components.status_badge import render_status_badge


def _get_service() -> CampaignService:
	settings = load_settings()
	return CampaignService(
		connector=create_connector(settings),
		delay_between_sends=settings.whatsapp_send_delay_seconds,
	)


def _goto_campaigns() -> None:
	st.session_state["nav_page"] = "Campaigns"
	st.rerun()


def render_dashboard_page() -> None:
	st.title("Dashboard")
	st.caption("Overview of your campaigns.")

	render_connector_status(load_settings())

	service = _get_service()
	with st.spinner("Loading metrics..."):
		metrics = service.get_dashboard_metrics()
		summaries = service.get_campaign_summaries()

	col1, col2, col3, col4 = st.columns(4)
	col1.metric("Campaigns", metrics.campaign_total)
	col2.metric("Contacts", metrics.contact_total)
	col3.metric("Messages sent", metrics.sent)
	col4.metric("Pending work", metrics.pending_work)

	st.subheader("Campaigns by status")
	status_cols = st.columns(3)
	for index, status in enumerate(CampaignStatus):
		status_cols[index % 3].metric(status.value, metrics.campaigns_by_status.get(status, 0))

	if summaries:
		st.subheader("Recent campaigns")
		for summary in summaries[:5]:
			card = st.container(border=True)
			with card:
				col_title, col_status, col_open = st.columns([3, 1, 1])
				with col_title:
					st.markdown(f"**{summary.campaign.name}**")
					st.caption(f"{summary.campaign.category or 'Uncategorized'} • {summary.contact_count} contacts")
				with col_status:
					render_status_badge(summary.campaign.status)
				with col_open:
					if st.button("Open", key=f"dash_open_{summary.campaign.id}"):
						st.session_state["selected_campaign_id"] = summary.campaign.id
						_goto_campaigns()
	else:
		st.info("No campaigns yet. Head to the Campaigns page to create one.")

	st.divider()
	if st.button("Create a new campaign"):
		st.session_state["phase4_mode"] = "wizard"
		st.session_state["phase4_step"] = 1
		st.session_state["phase4_campaign_id"] = None
		_goto_campaigns()
