from __future__ import annotations

from pathlib import Path

import streamlit as st

from app.config import load_settings
from app.messaging.connection_state import ConnectionState
from app.services.whatsapp_service import get_whatsapp_service

_STATE_LABELS = {
	ConnectionState.DISCONNECTED: "Disconnected",
	ConnectionState.CONNECTING: "Connecting…",
	ConnectionState.CONNECTED: "Connected",
	ConnectionState.QR_REQUIRED: "QR Required",
	ConnectionState.ERROR: "Error",
}


def _render_whatsapp_panel(settings) -> None:
	service = get_whatsapp_service()
	state = service.state()

	st.subheader("WhatsApp")
	if settings.messaging_provider == "whatsapp_web" and settings.whatsapp_enabled:
		st.write(f"**Status:** {_STATE_LABELS.get(state, state.value)}")

		if service.recovery_required():
			st.error(
				"Previous browser session could not be stopped safely. "
				"Restart the application before reconnecting."
			)
			return

		if state == ConnectionState.ERROR:
			st.error(service.error() or "Unknown error.")
			if st.button("Connect", type="primary"):
				service.clear_error()
				service.connect()
				st.rerun()
			return

		if state == ConnectionState.QR_REQUIRED:
			qr = service.qr_image()
			if qr:
				st.image(qr, caption="Scan this QR code with your phone to log in.")
			else:
				st.caption("Waiting for QR…")
			if st.button("Refresh QR", key="refresh_qr"):
				service.refresh_qr()
				st.rerun()

		if state in (ConnectionState.DISCONNECTED, ConnectionState.ERROR, ConnectionState.QR_REQUIRED):
			if st.button("Connect", type="primary", key="wa_connect"):
				service.connect()
				st.rerun()
		elif state == ConnectionState.CONNECTED:
			st.success("WhatsApp Web is connected.")
			if st.button("Disconnect", key="wa_disconnect"):
				service.disconnect()
				st.rerun()
		else:
			st.caption("Connecting to WhatsApp Web…")
	else:
		st.warning("SIMULATION MODE — NO WHATSAPP MESSAGE WILL BE SENT")
		st.write("**Status:** Mock")
		st.caption("Mock connector active (WhatsApp disabled). Configure MESSAGING_PROVIDER=whatsapp_web to enable.")


def render_settings_page() -> None:
	st.title("Settings")
	st.caption("Application configuration.")

	settings = load_settings()

	st.subheader("Application")
	st.write(f"**Name:** {settings.app_name}")
	st.write(f"**Environment:** {settings.app_env}")
	st.write(f"**Log level:** {settings.log_level}")

	st.subheader("Storage")
	for label, key in [
		("Storage path", "storage_path"),
		("Uploads", "upload_path"),
		("Sessions", "session_path"),
		("WhatsApp session", "whatsapp_session_dir"),
	]:
		value = getattr(settings, key)
		path = Path(value)
		st.write(f"**{label}:** {value} (`{'exists' if path.exists() else 'missing'}`)")

	st.subheader("Database")
	st.write(f"**URL:** {settings.database_url}")

	_render_whatsapp_panel(settings)
