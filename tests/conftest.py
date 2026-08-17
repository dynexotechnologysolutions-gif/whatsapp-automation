import pytest
import app.config as config_module
from app.config import load_settings
from app.services.whatsapp_service import get_whatsapp_service, reset_whatsapp_service

@pytest.fixture(autouse=True)
def _isolate_dotenv(monkeypatch, tmp_path):
	# Unit tests must never load a developer/production .env: the real app
	# loads it inside load_settings(). Point the loader at a non-existent
	# file (and reset the load-once flag and parsed values) so every test
	# is fully isolated.
	monkeypatch.setattr(config_module, "_DOTENV_PATH", tmp_path / "_no_env" / ".env")
	monkeypatch.setattr(config_module, "_DOTENV_VALUES", {})
	monkeypatch.setattr(config_module, "_dotenv_loaded", False)

def pytest_addoption(parser):
    parser.addoption("--live", action="store_true", help="run live WhatsApp Web tests")

def pytest_collection_modifyitems(config, items):
    if not config.getoption("--live"):
        skip_live = pytest.mark.skip(reason="need --live option to run")
        for item in items:
            if "live" in item.keywords:
                item.add_marker(skip_live)

@pytest.fixture
def live_service(monkeypatch):
    settings = load_settings()
    if not settings.whatsapp_enabled:
        pytest.skip("WHATSAPP_ENABLED must be true for live tests")
    if not settings.test_whatsapp_number:
        pytest.skip("TEST_WHATSAPP_NUMBER must be set for live tests")
    
    # We use the real service singleton, but it must be fresh
    reset_whatsapp_service()
    service = get_whatsapp_service()
    yield service
    service.disconnect()
    reset_whatsapp_service()
