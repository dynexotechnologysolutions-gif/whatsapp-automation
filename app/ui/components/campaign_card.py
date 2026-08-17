from __future__ import annotations

import streamlit as st

from app.models.campaign import Campaign


def render_campaign_card(campaign: Campaign, contact_count: int) -> None:
	status = campaign.status.value if hasattr(campaign.status, "value") else str(campaign.status)
	st.write(f"**{campaign.name}**")
	st.caption(f"{campaign.category or 'Uncategorized'} • {contact_count} contacts • {status}")