from __future__ import annotations

import streamlit as st

from app.config import AppSettings, PROVIDER_WHATSAPP_WEB
from app.messaging.connection_state import ConnectionState
from app.services.whatsapp_service import get_whatsapp_service

SIMULATION_BANNER = "SIMULATION MODE — NO WHATSAPP MESSAGE WILL BE SENT"


def is_simulation_mode(settings: AppSettings) -> bool:
	"""True when the active provider is the mock/simulation provider."""
	return settings.messaging_provider != PROVIDER_WHATSAPP_WEB


def render_connector_status(settings: AppSettings) -> None:
	"""Render an unambiguous, consistent provider banner.

	Mock: explicit simulation warning — campaigns marked 'Sent' are simulated
	and were NOT delivered via WhatsApp. Real WhatsApp: the live connection
	state via the WhatsAppService singleton. In real mode this only reads the
	singleton's state; it never constructs a second connector or browser owner.
	"""
	if is_simulation_mode(settings):
		st.warning(SIMULATION_BANNER)
		st.caption(
			"Active provider: **mock**. Campaigns marked 'Sent' are simulated only — "
			"no real WhatsApp message was delivered."
		)
		return

	service = get_whatsapp_service()
	state = service.state()
	if state == ConnectionState.CONNECTED:
		st.success("REAL WHATSAPP WEB — CONNECTED")
		st.caption("Active provider: **whatsapp_web**. Messages are sent through WhatsApp Web.")
	elif state == ConnectionState.QR_REQUIRED:
		st.warning("REAL WHATSAPP WEB — LOGIN REQUIRED")
		st.caption("Active provider: **whatsapp_web**. Scan the QR code on the Settings page to connect.")
	elif state == ConnectionState.CONNECTING:
		st.info("REAL WHATSAPP WEB — CONNECTING…")
		st.caption("Active provider: **whatsapp_web**.")
	else:
		st.warning("REAL WHATSAPP WEB — DISCONNECTED — CONNECT REQUIRED")
		st.caption("Active provider: **whatsapp_web**. Connect on the Settings page before sending.")