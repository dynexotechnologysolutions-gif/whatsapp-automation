from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

# Ensure the repository root is on sys.path when Streamlit runs this file directly.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import (
	InvalidMessagingConfiguration,
	ensure_storage_directories,
	load_settings,
)
from app.database.connection import initialize_database
from app.ui.campaigns import render_campaigns_page
from app.ui.dashboard import render_dashboard_page
from app.ui.navigation import render_navigation
from app.ui.settings import render_settings_page
from app.ui.templates import render_templates_page
from app.utils.logger import get_logger

# Installed once per process; safe to call on every Streamlit rerun.
_shutdown_handlers_installed = False


def _install_shutdown_handlers_once() -> None:
	global _shutdown_handlers_installed
	if _shutdown_handlers_installed:
		return
	from app.lifecycle import install_shutdown_handlers
	# Signal handlers only for direct script execution; under `streamlit run`
	# Streamlit owns SIGINT/SIGTERM handling.
	install_shutdown_handlers(register_signals=__name__ == "__main__")
	_shutdown_handlers_installed = True


def render_app() -> None:
	try:
		settings = load_settings()
	except InvalidMessagingConfiguration as exc:
		# Phase 11.9: an invalid/unsafe messaging configuration is a hard
		# startup failure — the app must never silently run as a mock sender.
		st.set_page_config(page_title="Configuration error", page_icon="⚠️", layout="wide")
		st.title("Configuration error")
		st.error(str(exc))
		st.caption(
			"Fix MESSAGING_PROVIDER / WHATSAPP_ENABLED in your .env or environment, then restart."
		)
		return

	ensure_storage_directories(settings)
	logger = get_logger("app.main", settings.log_level)
	_install_shutdown_handlers_once()

	try:
		initialize_database(settings.database_url)
		# Phase 11.4 + Phase 12: campaign recovery runs once per process on
		# startup only — never on every Streamlit rerun.
		from app.services.campaign_service import recover_stale_campaigns_once

		recover_stale_campaigns_once()
	except Exception:
		logger.exception("Database initialization failed")
		st.set_page_config(page_title=settings.app_name, page_icon="📱", layout="wide")
		st.title(settings.app_name)
		st.error("Unable to initialize the local database.")
		return

	st.set_page_config(page_title=settings.app_name, page_icon="📱", layout="wide")

	st.title(settings.app_name)
	st.caption("A lightweight local foundation for future campaign workflows.")

	page = render_navigation()

	if page == "Dashboard":
		render_dashboard_page()
	elif page == "Campaigns":
		render_campaigns_page()
	elif page == "Templates":
		render_templates_page()
	else:
		render_settings_page()

	logger.info("Rendered %s page", page)


if __name__ == "__main__":
    render_app()
