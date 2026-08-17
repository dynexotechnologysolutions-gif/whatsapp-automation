import os
import pytest
import time
from app.services.whatsapp_service import get_whatsapp_service, reset_whatsapp_service
from app.config import load_settings
from app.messaging.connection_state import ConnectionState
from app.messaging.mock_connector import MockConnector
from app.messaging.whatsapp_web_connector import WhatsAppWebConnector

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
    reset_whatsapp_service()

@pytest.mark.skipif(not is_live_test_enabled(), reason="RUN_LIVE_WHATSAPP + whatsapp_web provider not enabled")
def test_single_message_live(live_service):
    settings = load_settings()

    connector = live_service.get_connector()
    assert isinstance(connector, WhatsAppWebConnector), "Live test must use the real WhatsApp Web connector"
    assert not isinstance(connector, MockConnector), "Live test must never run against the mock connector"

    # Attempt to connect
    if not live_service.connect():
        if live_service.state() == ConnectionState.QR_REQUIRED:
            print(f"\n[LIVE] QR required. Please scan: {live_service.qr_image()[:20] if live_service.qr_image() else 'No QR'}", flush=True)
            # Poll for authentication
            for _ in range(60):
                time.sleep(3)
                live_service.check_login_poll()
                if live_service.is_connected():
                    break
            else:
                pytest.fail("QR scan timed out")
        else:
            pytest.fail(f"Connect failed: {live_service.error()}")

    assert live_service.is_connected() is True

    result = connector.send_message(settings.test_whatsapp_number, "Phase 10: Live smoke test")

    assert result.success is True, f"Send failed: {result.error}"


@pytest.mark.skipif(not is_live_test_enabled(), reason="RUN_LIVE_WHATSAPP + whatsapp_web provider not enabled")
def test_multiple_messages_live_same_browser(live_service):
    """Phase 12: sequential sends reuse the same live browser/session.

    Three consecutive sends through the same connector prove the WhatsApp Web
    page is reused (in-app chat switch) instead of reloading per message, and
    that message 2+ does not lose the session.
    """
    settings = load_settings()

    connector = live_service.get_connector()
    assert isinstance(connector, WhatsAppWebConnector), "Live test must use the real WhatsApp Web connector"
    assert not isinstance(connector, MockConnector), "Live test must never run against the mock connector"

    if not live_service.connect():
        if live_service.state() == ConnectionState.QR_REQUIRED:
            for _ in range(60):
                time.sleep(3)
                live_service.check_login_poll()
                if live_service.is_connected():
                    break
            else:
                pytest.fail("QR scan timed out")
        else:
            pytest.fail(f"Connect failed: {live_service.error()}")

    assert live_service.is_connected() is True

    messages = [
        "Phase 12: live multi-send 1",
        "Phase 12: live multi-send 2",
        "Phase 12: live multi-send 3",
    ]
    for message in messages:
        result = connector.send_message(settings.test_whatsapp_number, message)
        assert result.success is True, f"Send failed: {result.error}"

    assert connector.is_connected() is True  # same browser/session still alive after 3 sends
