from pathlib import Path

from app.config import ensure_storage_directories, load_settings


def test_config_loads_defaults(monkeypatch):
    monkeypatch.delenv("APP_NAME", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("LOG_LEVEL", raising=False)

    settings = load_settings()

    assert settings.app_name == "WhatsApp Campaign Sender"
    assert settings.app_env == "development"
    assert settings.log_level == "INFO"


def test_storage_directories_are_created(tmp_path):
    settings = load_settings()
    settings.storage_path = str(tmp_path / "storage")
    settings.upload_path = str(tmp_path / "uploads")
    settings.session_path = str(tmp_path / "sessions")

    ensure_storage_directories(settings)

    assert Path(settings.storage_path).exists()
    assert Path(settings.upload_path).exists()
    assert Path(settings.session_path).exists()
