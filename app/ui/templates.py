from __future__ import annotations

import streamlit as st

from app.services.template_service import TemplateService


def _get_service() -> TemplateService:
	return TemplateService()


def _render_create_form() -> None:
	with st.form("create_template_form"):
		name = st.text_input("Name")
		description = st.text_area("Description")
		content = st.text_area(
			"Content",
			help="Use {{business_name}}, {{owner_name}}, {{phone}}, {{city}}, {{website}}, {{instagram}}, {{email}} placeholders.",
		)
		if st.form_submit_button("Create"):
			try:
				service = _get_service()
				service.create_template(name, content, description=description or None)
				st.success("Template created.")
				st.rerun()
			except ValueError as exc:
				st.error(str(exc))


def _render_edit_form(template_id: int, name: str, description: str | None, content: str) -> None:
	with st.form(f"edit_template_{template_id}"):
		edit_name = st.text_input("Name", value=name, key=f"name_{template_id}")
		edit_description = st.text_area("Description", value=description or "", key=f"desc_{template_id}")
		edit_content = st.text_area("Content", value=content, key=f"content_{template_id}")
		if st.form_submit_button("Save changes"):
			try:
				service = _get_service()
				service.update_template(
					template_id,
					name=edit_name,
					description=edit_description or None,
					content=edit_content,
				)
				st.success("Template updated.")
				st.rerun()
			except ValueError as exc:
				st.error(str(exc))


def render_templates_page() -> None:
	st.title("Templates")
	st.caption("Manage your message templates.")

	service = _get_service()

	with st.expander("Create a new template", expanded=False):
		_render_create_form()

	templates = service.list_templates()
	if not templates:
		st.info("No templates yet. Create one above to use in your campaigns.")
		return

	for template in templates:
		card = st.container(border=True)
		with card:
			header_col, delete_col = st.columns([3, 1])
			with header_col:
				st.markdown(f"**{template.name}**")
				st.caption(template.description or "")
			with delete_col:
				if st.button("Delete", key=f"del_{template.id}", use_container_width=True):
					try:
						service.delete_template_safe(template.id)
						st.success("Template deleted.")
						st.rerun()
					except ValueError as exc:
						st.error(str(exc))

			job_count, campaign_count = service.get_template_usage(template.id)
			st.caption(f"Used by {campaign_count} campaign(s) and {job_count} message job(s)")
			st.code(template.content, language="text")
			variables = service.extract_variables(template.content)
			if variables:
				st.caption("Variables: " + ", ".join(variables))

			with st.expander("Edit template"):
				_render_edit_form(template.id, template.name, template.description, template.content)
