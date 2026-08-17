from __future__ import annotations

import streamlit as st

_STATUS_COLORS: dict[str, str] = {
	"DRAFT": "gray",
	"READY": "blue",
	"RUNNING": "green",
	"PAUSED": "orange",
	"STOPPED": "red",
	"COMPLETED": "violet",
}


def status_color(status: object) -> str:
	label = status.value if hasattr(status, "value") else str(status)
	return _STATUS_COLORS.get(label.upper(), "gray")


def render_status_badge(status: object) -> None:
	"""Render a color-coded badge for a campaign or message status."""
	label = status.value if hasattr(status, "value") else str(status)
	try:
		st.badge(label, color=status_color(label))
	except TypeError:
		st.badge(label)
