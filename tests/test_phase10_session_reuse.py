import pytest
import time
from app.services.whatsapp_service import get_whatsapp_service, reset_whatsapp_service
from app.config import load_settings
from app.messaging.connection_state import ConnectionState
from app.messaging.mock_connector import MockConnector
from app.messaging.whatsapp_web_connector import WhatsAppWebConnector
import os

def is_live_test_enabled():
    # Phase 11.9: a real send requires the real provider fully enabled — the
    # test must never silently run against the mock/simulation provider.
    return (
        os.getenv("RUN_LIVE_WHATSAPP") == "1"
        and os.getenv("MESSAGING_PROVIDER") == "whatsapp_web"
        and os.getenv("WHATSAPP_ENABLED") == "true"
    )

@pytest.fixture
def live_service():
    settings = load_settings()
    if not settings.test_whatsapp_number:
        pytest.skip("TEST_WHATSAPP_NUMBER not configured")
    service = get_whatsapp_service()
    yield service
    service.disconnect()
    # We do NOT reset_whatsapp_service here to allow session reuse across tests if needed, 
    # but for true isolation we should probably reset. 
    # For this persistence test, I need to keep the singleton alive or manage it.

@pytest.mark.skipif(not is_live_test_enabled(), reason="RUN_LIVE_WHATSAPP + whatsapp_web provider not enabled")
def test_session_reuse_live(live_service):
    settings = load_settings()

    connector = live_service.get_connector()
    assert isinstance(connector, WhatsAppWebConnector), "Live test must use the real WhatsApp Web connector"
    assert not isinstance(connector, MockConnector), "Live test must never run against the mock connector"

    # 1. First connect (should be authenticated if already scanned)
    assert live_service.connect() is True
    assert live_service.is_connected() is True
    live_service.disconnect()
    
    # 2. Second connect (should be immediate)
    assert live_service.connect() is True
    assert live_service.is_connected() is True

    # Re-fetch the CURRENT connector: after a disconnect the service swaps in
    # a brand-new single-owner connector, and the previous one is shut down.
    # Sending through the stale reference is a caller error, not a valid path.
    connector = live_service.get_connector()
    assert isinstance(connector, WhatsAppWebConnector)

    # Send a message to confirm it's truly usable
    result = connector.send_message(settings.test_whatsapp_number, "Phase 10: Live session reuse test")
    assert result.success is True
    
    live_service.disconnect()
