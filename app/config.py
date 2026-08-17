from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from dotenv import dotenv_values
from pydantic import BaseModel

# Messaging providers (see .env.example). "mock" is simulation-only; a real
# WhatsApp Web provider must be explicitly configured with WHATSAPP_ENABLED.
PROVIDER_MOCK = "mock"
PROVIDER_WHATSAPP_WEB = "whatsapp_web"
_VALID_PROVIDERS = frozenset({PROVIDER_MOCK, PROVIDER_WHATSAPP_WEB})

# The project's .env lives at the repository root. Using an explicit path
# (from this file's location, not the process cwd) keeps configuration
# discovery stable regardless of how the app is launched (e.g. Streamlit).
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_DOTENV_PATH = _PROJECT_ROOT / ".env"
_DOTENV_VALUES: dict[str, str] = {}
_dotenv_loaded = False


def _ensure_dotenv_loaded() -> None:
	"""Parse the project's .env once.

	The values are kept in a module-level dict and merged per-lookup; the
	process environment is never mutated, so precedence stays explicit and
	no stale values leak into other lookups or tests.
	"""
	global _dotenv_loaded
	if _dotenv_loaded:
		return
	if _DOTENV_PATH.is_file():
		_DOTENV_VALUES.update(dotenv_values(_DOTENV_PATH))
	_dotenv_loaded = True


def _env(key: str, default: str | None = None) -> str | None:
	"""Process environment wins; the project .env fills the gaps."""
	value = os.getenv(key)
	if value is not None:
		return value
	return _DOTENV_VALUES.get(key, default)


class InvalidMessagingConfiguration(ValueError):
	"""Raised when MESSAGING_PROVIDER cannot be resolved safely.

	Production safety (Phase 11.9): an explicitly configured real WhatsApp
	provider must never degrade silently into mock/simulation sending.
	Unknown provider values and ``whatsapp_web`` without
	``WHATSAPP_ENABLED=true`` are configuration errors surfaced loudly.
	"""


class AppSettings(BaseModel):
    app_name: str = "WhatsApp Campaign Sender"
    app_env: str = "development"
    database_url: str = "sqlite:///./storage/app.db"
    log_level: str = "INFO"
    storage_path: str = "./storage"
    upload_path: str = "./storage/uploads"
    session_path: str = "./storage/sessions"
    whatsapp_session_dir: str = "./storage/sessions/whatsapp"
    messaging_provider: str = "mock"
    whatsapp_enabled: bool = False
    whatsapp_headless: bool = False
    whatsapp_send_delay_seconds: float = 5.0
    whatsapp_connect_timeout_seconds: float = 120.0
    whatsapp_send_timeout_seconds: float = 45.0
    disconnect_shutdown_timeout_s: float = 10.0
    # OPT-IN send pacing: when enabled the worker enforces a minimum interval
    # between outbound send attempts. Disabled by default -> existing behavior.
    rate_limit_enabled: bool = False
    whatsapp_min_send_interval_seconds: float = 5.0
    test_whatsapp_number: str | None = None


def load_settings() -> AppSettings:
	_ensure_dotenv_loaded()

	def _bool_env(key: str, default: bool) -> bool:
		value = _env(key)
		if value is None:
			return default
		return value.strip().lower() in ("1", "true", "yes", "on")

	def _float_env(key: str, default: float) -> float:
		value = _env(key)
		if value is None:
			return default
		try:
			return float(value)
		except ValueError:
			return default

	settings = AppSettings(
		app_name=_env("APP_NAME", "WhatsApp Campaign Sender"),
		app_env=_env("APP_ENV", "development"),
		database_url=_env("DATABASE_URL", "sqlite:///./storage/app.db"),
		log_level=_env("LOG_LEVEL", "INFO"),
		storage_path=_env("STORAGE_PATH", "./storage"),
		upload_path=_env("UPLOAD_PATH", "./storage/uploads"),
		session_path=_env("SESSION_PATH", "./storage/sessions"),
		whatsapp_session_dir=_env("WHATSAPP_SESSION_DIR", "./storage/sessions/whatsapp"),
		messaging_provider=_env("MESSAGING_PROVIDER", PROVIDER_MOCK),
		whatsapp_enabled=_bool_env("WHATSAPP_ENABLED", False),
		whatsapp_headless=_bool_env("WHATSAPP_HEADLESS", False),
		whatsapp_send_delay_seconds=_float_env("WHATSAPP_SEND_DELAY_SECONDS", 5.0),
		whatsapp_connect_timeout_seconds=_float_env("WHATSAPP_CONNECT_TIMEOUT_SECONDS", 120.0),
		whatsapp_send_timeout_seconds=_float_env("WHATSAPP_SEND_TIMEOUT_SECONDS", 45.0),
		disconnect_shutdown_timeout_s=_float_env(
			"WHATSAPP_DISCONNECT_SHUTDOWN_TIMEOUT_SECONDS", 10.0
		),
		rate_limit_enabled=_bool_env("RATE_LIMIT_ENABLED", False),
		whatsapp_min_send_interval_seconds=_float_env(
			"WHATSAPP_MIN_SEND_INTERVAL_SECONDS", 5.0
		),
		test_whatsapp_number=_env("TEST_WHATSAPP_NUMBER"),
	)
	_validate_messaging_config(settings)
	return settings


def _validate_messaging_config(settings: AppSettings) -> None:
    if settings.messaging_provider not in _VALID_PROVIDERS:
        raise InvalidMessagingConfiguration(
            f"Invalid MESSAGING_PROVIDER value {settings.messaging_provider!r}. "
            "Use 'mock' (simulation only) or 'whatsapp_web' (real WhatsApp Web)."
        )
    if settings.messaging_provider == PROVIDER_WHATSAPP_WEB and not settings.whatsapp_enabled:
        raise InvalidMessagingConfiguration(
            "MESSAGING_PROVIDER=whatsapp_web requires WHATSAPP_ENABLED=true. "
            "Refusing to silently fall back to mock sending."
        )


def resolve_path(path_value: str, base_dir: Optional[Path] = None) -> Path:
    path = Path(path_value)
    if path.is_absolute():
        return path
    base = base_dir or Path(__file__).resolve().parent.parent
    return (base / path).resolve()


def ensure_storage_directories(settings: Optional[AppSettings] = None) -> None:
    settings = settings or load_settings()
    for path_value in [settings.storage_path, settings.upload_path, settings.session_path, settings.whatsapp_session_dir]:
        resolve_path(path_value).mkdir(parents=True, exist_ok=True)
