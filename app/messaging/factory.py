from __future__ import annotations

from app.config import (
	AppSettings,
	InvalidMessagingConfiguration,
	PROVIDER_MOCK,
	PROVIDER_WHATSAPP_WEB,
	load_settings,
)
from app.messaging.base import MessagingConnector
from app.messaging.mock_connector import MockConnector


def create_connector(settings: AppSettings | None = None) -> MessagingConnector:
	"""Select the messaging connector (selection only — never lifecycle).

	- ``mock`` (default): deterministic ``MockConnector`` for tests/dev —
	  simulation only, never a real WhatsApp send.
	- ``whatsapp_web`` (requires ``whatsapp_enabled``): the shared
	  ``WhatsAppWebConnector`` owned by the ``WhatsAppService`` singleton,
	  so Settings and the worker always use the same browser session.

	Safety (Phase 11.9): there is NO silent fallback to mock. An explicit
	``whatsapp_web`` provider that is not fully enabled, or an unknown
	provider value, raises ``InvalidMessagingConfiguration`` instead of
	pretending to send via a mock.
	"""
	settings = settings or load_settings()

	if settings.messaging_provider == PROVIDER_WHATSAPP_WEB:
		if not settings.whatsapp_enabled:
			raise InvalidMessagingConfiguration(
				"MESSAGING_PROVIDER=whatsapp_web requires WHATSAPP_ENABLED=true. "
				"Refusing to silently fall back to mock sending."
			)
		from app.services.whatsapp_service import get_whatsapp_service  # lazy; avoids cycles

		return get_whatsapp_service().get_connector()

	if settings.messaging_provider == PROVIDER_MOCK:
		return MockConnector()

	raise InvalidMessagingConfiguration(
		f"Invalid MESSAGING_PROVIDER value {settings.messaging_provider!r}. "
		"Use 'mock' (simulation only) or 'whatsapp_web' (real WhatsApp Web)."
	)
