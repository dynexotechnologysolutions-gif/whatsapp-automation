from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app.messaging.whatsapp_web_connector import WhatsAppWebConnector
from app.messaging.base import MessagingConnector

APP_ROOT = Path(__file__).resolve().parent.parent / "app"


def _iter_py_files(directory: Path):
	for path in sorted(directory.rglob("*.py")):
		if "__pycache__" not in str(path):
			yield path


def _import_names(tree: ast.AST) -> list[str]:
	"""Collect import names, skipping any inside function bodies.

	Lazy imports (inside functions) must not count as module-scope imports:
	the module remains importable without that dependency installed.
	"""
	names: list[str] = []
	for child in ast.iter_child_nodes(tree):
		if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
			continue
		if isinstance(child, ast.Import):
			names.extend(alias.name for alias in child.names)
		elif isinstance(child, ast.ImportFrom):
			if child.module:
				names.append(child.module)
			names.extend(alias.name for alias in child.names)
		else:
			names.extend(_import_names(child))
	return names


def _module_imports(module_file: Path) -> list[str]:
	tree = ast.parse(module_file.read_text(encoding="utf-8"), filename=str(module_file))
	return _import_names(tree)


def _any_starts_with(names: list[str], prefix: str) -> bool:
	return any(name == prefix or name.startswith(prefix + ".") for name in names)


def test_no_module_scope_playwright_import_in_app():
	for path in _iter_py_files(APP_ROOT):
		names = _module_imports(path)
		assert not _any_starts_with(names, "playwright"), f"{path} imports playwright at module scope"


def test_worker_never_imports_browser_machinery():
	worker = APP_ROOT / "worker" / "campaign_worker.py"
	names = _module_imports(worker)
	for forbidden in ("playwright", "selenium", "whatsapp_web_connector", "browser_executor", "whatsapp_service"):
		assert not _any_starts_with(names, forbidden), f"campaign_worker imports {forbidden}"


def test_campaign_service_never_imports_playwright_or_whatsapp_service():
	service = APP_ROOT / "services" / "campaign_service.py"
	names = _module_imports(service)
	for forbidden in ("playwright", "selenium", "whatsapp_service"):
		assert not _any_starts_with(names, forbidden), f"campaign_service imports {forbidden}"


def test_transport_isolated_from_service_and_ui():
	transport = APP_ROOT / "messaging" / "transport.py"
	names = _module_imports(transport)
	for forbidden in ("whatsapp_service", "app.ui"):
		assert not _any_starts_with(names, forbidden), f"transport imports {forbidden}"


def test_browser_executor_isolated_from_service_and_ui():
	executor = APP_ROOT / "messaging" / "browser_executor.py"
	names = _module_imports(executor)
	for forbidden in ("whatsapp_service", "app.ui", "streamlit"):
		assert not _any_starts_with(names, forbidden), f"browser_executor imports {forbidden}"


def test_connector_never_imports_streamlit_or_factory():
	connector = APP_ROOT / "messaging" / "whatsapp_web_connector.py"
	names = _module_imports(connector)
	for forbidden in ("streamlit", "app.messaging.factory"):
		assert not _any_starts_with(names, forbidden), f"whatsapp_web_connector imports {forbidden}"


def test_factory_never_imports_ui():
	factory = APP_ROOT / "messaging" / "factory.py"
	names = _module_imports(factory)
	for forbidden in ("streamlit", "app.ui"):
		assert not _any_starts_with(names, forbidden), f"factory imports {forbidden}"


def test_no_session_state_outside_ui():
	for path in _iter_py_files(APP_ROOT):
		if "ui" in path.parts:
			continue
		tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
		for node in ast.walk(tree):
			if isinstance(node, ast.Attribute) and node.attr == "session_state":
				pytest.fail(f"{path} touches st.session_state outside app/ui/")


def test_connector_implements_messaging_connector():
	assert issubclass(WhatsAppWebConnector, MessagingConnector)


def test_transport_behind_browser_transport():
	from app.messaging import transport as transport_module

	import inspect

	assert hasattr(transport_module, "BrowserTransport")
	assert hasattr(transport_module, "PlaywrightTransport")


def test_import_app_main_in_mock_mode():
	import app.main  # noqa: F401  (no playwright required in mock mode)


def test_no_message_content_in_transport_logs_or_console():
	"""Phase 11.9 audit: message contents must never reach logs/console.

	The composer-text debug dump and the ``console.log("DEBUG: ...")``
	artifact in ``wait_for_function`` were removed because they leaked the
	outbound message body (PII) on every send / timeout.
	"""
	transport = APP_ROOT / "messaging" / "transport.py"
	text = transport.read_text(encoding="utf-8")
	assert "console.log(" not in text, "transport.py still prints to the browser console"
	assert "Composer text:" not in text, "transport.py still logs message content"


def test_op_send_never_logs_phone_number():
	"""Phase 11.9 audit: the send op must not log the phone number (PII)."""
	executor = APP_ROOT / "messaging" / "browser_executor.py"
	text = executor.read_text(encoding="utf-8")
	assert "opening chat for" not in text, "browser_executor logs phone in _op_send"
	assert "chat not ready for" not in text, "browser_executor logs phone in _op_send"


def test_transport_imports_delivery_state():
	"""Phase 11.9: PlaywrightTransport builds SendResult with DeliveryState.

	The import was missing, so every REAL send raised
	``NameError: name 'DeliveryState' is not defined`` mid-send and was
	wrapped as ``TransportSessionLost`` -> every live send failed.
	"""
	transport = APP_ROOT / "messaging" / "transport.py"
	text = transport.read_text(encoding="utf-8")
	assert "DeliveryState" in text, "transport.py must reference DeliveryState"
	assert (
		"from app.messaging.base import DeliveryState, SendResult" in text
	), "transport.py must import DeliveryState for its send results"
