from __future__ import annotations

import pandas as pd
import streamlit as st

from app.core.csv_manager import CSVImportResult


def render_csv_preview(result: CSVImportResult) -> None:
	rows = [
		{
			"Row": preview.row_number,
			"Business Name": preview.business_name or "",
			"Phone": preview.phone or "",
			"Status": preview.status,
			"Reason": preview.reason or "",
		}
		for preview in result.preview_rows
	]
	if rows:
		st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
	else:
		st.info("No preview data available.")