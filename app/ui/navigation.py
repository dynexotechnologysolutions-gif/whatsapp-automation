from __future__ import annotations

import streamlit as st

PAGE_NAMES = ["Dashboard", "Campaigns", "Templates", "Settings"]


def render_navigation() -> str:
    """Render the sidebar navigation; returns the selected page name."""
    st.sidebar.header("Navigation")
    default_index = 0
    if st.session_state.get("nav_page") in PAGE_NAMES:
        default_index = PAGE_NAMES.index(st.session_state["nav_page"])
    return st.sidebar.radio("Go to", PAGE_NAMES, index=default_index, key="nav_page")
