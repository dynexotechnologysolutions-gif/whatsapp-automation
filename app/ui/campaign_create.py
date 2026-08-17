from __future__ import annotations

import pandas as pd
import streamlit as st

from app.core.csv_manager import CSVImportResult
from app.core.template_renderer import TemplateRenderResult
from app.models.campaign import Campaign
from app.models.contact import Contact
from app.services.campaign_service import CampaignService
from app.services.csv_service import CSVImportError


def _ensure_state_defaults() -> None:
	defaults = {
		"phase4_step": 1,
		"phase4_mode": "wizard",
		"phase4_campaign_id": None,
		"phase4_uploaded_csv_bytes": None,
		"phase4_uploaded_csv_name": None,
		"phase4_csv_preview": None,
		"phase4_selected_template_id": None,
		"phase4_import_result": None,
		"phase4_preview_results": None,
		"phase4_preview_sample_size": 5,
	}
	for key, value in defaults.items():
		st.session_state.setdefault(key, value)


def _clear_temporary_workflow_data() -> None:
	for key in ["phase4_uploaded_csv_bytes", "phase4_uploaded_csv_name", "phase4_csv_preview", "phase4_import_result", "phase4_preview_results"]:
		st.session_state.pop(key, None)


def _set_step(step: int) -> None:
	st.session_state["phase4_step"] = step


def _format_status(status: object) -> str:
	return status.value if hasattr(status, "value") else str(status)


def _render_preview_dataframe(result: CSVImportResult) -> None:
	if not result.preview_rows:
		st.info("Upload a CSV file to see a preview.")
		return

	rows = [
		{
			"Row": item.row_number,
			"Business Name": item.business_name or "",
			"Phone": item.phone or "",
			"Status": item.status,
			"Reason": item.reason or "",
		}
		for item in result.preview_rows
	]
	st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)


def _render_message_preview_dataframe(results: list[TemplateRenderResult], contacts: list[Contact]) -> None:
	rows: list[dict[str, object]] = []
	for contact, render_result in zip(contacts, results, strict=False):
		preview_text = render_result.message[:120] + ("..." if len(render_result.message) > 120 else "")
		rows.append(
			{
				"Business": contact.business_name,
				"Phone": contact.phone,
				"Preview": preview_text,
				"Status": "OK" if render_result.success else "ERROR",
			}
		)

	if rows:
		st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
	else:
		st.info("No contacts available for preview.")


def render_campaign_wizard(service: CampaignService) -> None:
	_ensure_state_defaults()
	step = int(st.session_state.get("phase4_step", 1))
	current_campaign_id = st.session_state.get("phase4_campaign_id")
	campaign = service.get_campaign(current_campaign_id) if current_campaign_id else None

	st.title("Create Campaign")
	progress_steps = ["Details", "Import Contacts", "Select Template", "Preview Messages", "Review", "Save"]
	st.progress(min(step / 5, 1.0))
	st.caption(" → ".join(f"{index + 1}. {label}" for index, label in enumerate(progress_steps[:-1])))

	if step == 1:
		st.subheader("1. Campaign Details")
		with st.form("phase4_campaign_details", clear_on_submit=False):
			name_value = st.text_input("Campaign Name *", value=campaign.name if campaign else "")
			category_value = st.text_input("Category", value=campaign.category if campaign and campaign.category else "")
			description_value = st.text_area("Description", value=campaign.description if campaign and campaign.description else "", height=120)
			submitted = st.form_submit_button("Continue")

		if submitted:
			try:
				if campaign is None:
					campaign = service.create_campaign(name_value, category=category_value or None, description=description_value or None)
					st.session_state["phase4_campaign_id"] = campaign.id
				else:
					campaign = service.update_campaign(campaign.id, name=name_value, category=category_value or None, description=description_value or None) or campaign
				st.success("Campaign details saved.")
				_set_step(2)
				st.rerun()
			except ValueError as exc:
				st.error(str(exc))
			return

		if st.button("Cancel"):
			_clear_temporary_workflow_data()
			st.session_state["phase4_mode"] = "list"
			st.session_state["phase4_step"] = 1
			st.rerun()
		return

	if campaign is None:
		st.error("Campaign not found.")
		if st.button("Back to Campaigns"):
			_clear_temporary_workflow_data()
			st.session_state["phase4_mode"] = "list"
			st.rerun()
		return

	if step == 2:
		st.subheader("2. Import Contacts")
		uploaded_file = st.file_uploader("Upload CSV", type=["csv"], accept_multiple_files=False)
		if uploaded_file is not None:
			st.session_state["phase4_uploaded_csv_bytes"] = uploaded_file.getvalue()
			st.session_state["phase4_uploaded_csv_name"] = uploaded_file.name
			preview_result = service.preview_csv(campaign.id, st.session_state["phase4_uploaded_csv_bytes"])
			st.session_state["phase4_csv_preview"] = preview_result

		preview_result = st.session_state.get("phase4_csv_preview")
		if isinstance(preview_result, CSVImportResult):
			st.write(f"File: {st.session_state.get('phase4_uploaded_csv_name') or preview_result.source_name}")
			metrics = st.columns(4)
			metrics[0].metric("Total rows", preview_result.total_rows)
			metrics[1].metric("Valid", preview_result.valid_rows)
			metrics[2].metric("Invalid", preview_result.invalid_rows)
			metrics[3].metric("Duplicates", preview_result.duplicate_rows + preview_result.existing_rows)
			if preview_result.errors:
				st.error(f"{len(preview_result.errors)} rows cannot be imported.")
			if preview_result.warnings:
				st.warning(f"{len(preview_result.warnings)} notices found.")
			_render_preview_dataframe(preview_result)

			import_disabled = preview_result.valid_rows == 0
			if st.button("Import Contacts", disabled=import_disabled):
				try:
					result = service.import_contacts(campaign.id, st.session_state["phase4_uploaded_csv_bytes"])
					st.session_state["phase4_import_result"] = result
					st.success(f"{result.valid_rows} contacts imported.")
					_set_step(3)
					st.rerun()
				except CSVImportError:
					st.error("Unable to import contacts. Please fix the CSV and try again.")

		if st.button("Back"):
			_set_step(1)
			st.rerun()
		return

	if step == 3:
		st.subheader("3. Select Template")
		templates = service.list_templates()
		if not templates:
			st.info("No message templates available. Create a template before configuring a campaign.")
			if st.button("Back"):
				_set_step(2)
				st.rerun()
			return

		template_options = {f"{template.name} — {template.description or 'No description'}": template for template in templates}
		labels = list(template_options.keys())
		selected_label = st.selectbox("Choose Message Template", labels, index=0 if st.session_state.get("phase4_selected_template_id") is None else next((index for index, template in enumerate(templates) if template.id == st.session_state.get("phase4_selected_template_id")), 0))
		selected_template = template_options[selected_label]
		st.session_state["phase4_selected_template_id"] = selected_template.id
		st.markdown("**Template Content**")
		st.code(selected_template.content, language="text")

		if st.button("Continue to Preview"):
			if campaign_service_preview_is_empty := not service.get_campaign_contacts(campaign.id):
				st.error("This campaign has no valid contacts. Import contacts before continuing.")
			else:
				_set_step(4)
				st.rerun()

		if st.button("Back", key="template_back"):
			_set_step(2)
			st.rerun()
		return

	if step == 4:
		st.subheader("4. Preview Messages")
		selected_template_id = st.session_state.get("phase4_selected_template_id")
		if selected_template_id is None:
			st.error("Select a message template before previewing messages.")
			if st.button("Back"):
				_set_step(3)
				st.rerun()
			return

		contacts = service.get_campaign_contacts(campaign.id)
		if not contacts:
			st.error("This campaign has no valid contacts.")
			if st.button("Back"):
				_set_step(2)
				st.rerun()
			return

		preview_results = service.preview_messages(campaign.id, selected_template_id, sample_size=min(10, len(contacts)))
		st.session_state["phase4_preview_results"] = preview_results
		sample_contacts = contacts[: len(preview_results)]
		warning_count = sum(len(result.warnings) for result in preview_results)
		error_count = sum(1 for result in preview_results if not result.success)
		if warning_count:
			st.warning(f"⚠ {warning_count} preview warnings across {len(preview_results)} contacts.")
		if error_count:
			st.error(f"❌ {error_count} contacts cannot be rendered.")
		_render_message_preview_dataframe(preview_results, sample_contacts)

		if st.button("Continue to Review"):
			_set_step(5)
			st.rerun()

		if st.button("Back", key="preview_back"):
			_set_step(3)
			st.rerun()
		return

	if step == 5:
		st.subheader("5. Review Campaign")
		summary = service.get_campaign_summary(campaign.id)
		if summary is None:
			st.error("Campaign not found.")
			return

		preview_results = st.session_state.get("phase4_preview_results") or []
		selected_template_id = st.session_state.get("phase4_selected_template_id")
		template = service.get_template(selected_template_id) if selected_template_id else None

		review_columns = st.columns(2)
		with review_columns[0]:
			st.write(f"**Name:** {summary.campaign.name}")
			st.write(f"**Category:** {summary.campaign.category or '—'}")
			st.write(f"**Contacts:** {summary.contact_count}")
			st.write(f"**Template:** {template.name if template else 'Not selected'}")
			st.write(f"**Invalid contacts:** {st.session_state.get('phase4_csv_preview').invalid_rows if isinstance(st.session_state.get('phase4_csv_preview'), CSVImportResult) else 0}")
			st.write(f"**Duplicate contacts:** {st.session_state.get('phase4_csv_preview').duplicate_rows + st.session_state.get('phase4_csv_preview').existing_rows if isinstance(st.session_state.get('phase4_csv_preview'), CSVImportResult) else 0}")
		with review_columns[1]:
			if preview_results:
				st.markdown("**Sample Message**")
				st.code(preview_results[0].message, language="text")
			else:
				st.info("No preview available.")

		buttons = st.columns([1, 1])
		with buttons[0]:
			if st.button("Back"):
				_set_step(4)
				st.rerun()
		with buttons[1]:
			if st.button("Save Campaign", type="primary"):
				try:
					service.update_campaign(campaign.id, template_id=selected_template_id)
					st.success("Campaign saved as DRAFT.")
					_clear_temporary_workflow_data()
					st.session_state["phase4_mode"] = "list"
					st.rerun()
				except ValueError as exc:
					st.error(str(exc))
		return

	st.error("Unknown wizard step.")