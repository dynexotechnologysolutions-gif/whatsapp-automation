from __future__ import annotations

import threading

from app.config import AppSettings, load_settings, resolve_path
from app.messaging.connection_state import ConnectionState
from app.messaging.session_lock import acquire
from app.messaging.whatsapp_web_connector import WhatsAppWebConnector
from app.services.whatsapp_service import WhatsAppService, get_whatsapp_service, reset_whatsapp_service
from tests.fakes import FakeBrowserTransport, FakeTransportFactory, FreshTransportFactory


def _service(tmp_path, transport: FakeBrowserTransport, **overrides) -> WhatsAppService:
	session_dir = tmp_path / "sessions"
	settings = AppSettings(whatsapp_session_dir=str(session_dir), **overrides)
	connector = WhatsAppWebConnector(
		FakeTransportFactory(transport),
		session_dir=str(session_dir),
		command_timeout_s=10.0,
	)
	return WhatsAppService(settings=settings, connector=connector)


def _monkeypatch_service_singleton(monkeypatch, service: WhatsAppService) -> None:
	monkeypatch.setattr("app.services.whatsapp_service._SERVICE", service)


def test_all_callers_share_single_browser_session(monkeypatch, tmp_path):
	from app.messaging.factory import create_connector

	transport = FakeBrowserTransport(logged_in=True)
	service = _service(tmp_path, transport)
	_monkeypatch_service_singleton(monkeypatch, service)

	settings = AppSettings(
		whatsapp_session_dir=str(tmp_path / "sessions"),
		messaging_provider="whatsapp_web",
		whatsapp_enabled=True,
	)
	connector_a = create_connector(settings)
	connector_b = create_connector(settings)
	assert connector_a is connector_b
	assert get_whatsapp_service().get_connector() is connector_a


def test_connection_lifecycle_covers_connecting_state(tmp_path):
	class SlowConnectTransport(FakeBrowserTransport):
		def __init__(self):
			super().__init__(logged_in=False, qr_bytes=b"QR")
			self.in_load = threading.Event()
			self.release = threading.Event()

		def load_wa(self):
			self.commands.append(("load_wa",))
			self.in_load.set()
			self.release.wait(5.0)

	transport = SlowConnectTransport()
	service = _service(tmp_path, transport)
	assert service.state() == ConnectionState.DISCONNECTED

	outcome: dict[str, object] = {}

	def run_connect() -> None:
		outcome["result"] = service.connect()

	thread = threading.Thread(target=run_connect)
	thread.start()
	assert transport.in_load.wait(5.0), "connect() never reached the browser"
	assert service.state() == ConnectionState.CONNECTING  # DISCONNECTED -> CONNECTING
	transport.release.set()
	thread.join(timeout=5)
	assert not thread.is_alive()

	assert outcome["result"] is False
	assert service.state() == ConnectionState.QR_REQUIRED
	assert service.qr_image() == b"QR"  # QR exposed while waiting for login

	transport.logged_in = True
	service.check_login_poll()
	assert service.state() == ConnectionState.CONNECTED  # QR_REQUIRED -> CONNECTED
	assert service.qr_image() is None  # stale QR never retained after login
	assert service.is_connected() is True
	service.disconnect()


def test_stale_qr_cleared_on_disconnect_and_reconnect_safe(tmp_path):
	transport = FakeBrowserTransport(logged_in=False, qr_bytes=b"QR")
	service = _service(tmp_path, transport)
	assert service.connect() is False
	assert service.qr_image() == b"QR"
	assert service.connect() is False  # repeated attempt stays safe, no duplicate session
	assert service.state() == ConnectionState.QR_REQUIRED
	service.disconnect()
	assert service.qr_image() is None

	transport.logged_in = True
	assert service.connect() is True
	assert service.qr_image() is None
	service.disconnect()


def test_session_lock_held_while_connected_and_released_on_disconnect(tmp_path):
	transport = FakeBrowserTransport(logged_in=True)
	service = _service(tmp_path, transport)
	lock_path = resolve_path(str(tmp_path / "sessions"))
	assert service.connect() is True
	try:
		acquire(lock_path)
	except Exception:
		pass
	else:
		raise AssertionError("second session incorrectly acquired the lock while connected")
	service.disconnect()
	handle = acquire(lock_path)
	handle.release()


def test_second_service_cannot_take_ownership(tmp_path):
	transport_a = FakeBrowserTransport(logged_in=True)
	service_a = _service(tmp_path, transport_a)
	assert service_a.connect() is True

	transport_b = FakeBrowserTransport(logged_in=True)
	service_b = _service(tmp_path, transport_b)
	assert service_b.connect() is False
	assert "already in use" in (service_b.error() or "").lower()
	assert service_b.state() == ConnectionState.ERROR

	service_a.disconnect()


def test_lock_released_after_failure_then_reacquired(tmp_path):
	transport = FakeBrowserTransport(fail_open=RuntimeError("boom"))
	service = _service(tmp_path, transport)
	assert service.connect() is False
	assert service.state() == ConnectionState.ERROR
	service.disconnect()  # cleanup releases the held lock

	lock_path = resolve_path(str(tmp_path / "sessions"))
	handle = acquire(lock_path)
	handle.release()

	transport.logged_in = True
	transport.fail_open = None  # a real fresh() connector would get a brand-new browser
	assert service.connect() is True  # lock reacquired on reconnect
	service.disconnect()


def test_connect_does_not_deadlock_on_service_lock(tmp_path):
	transport = FakeBrowserTransport(logged_in=True)
	service = _service(tmp_path, transport)

	outcome: dict[str, object] = {}

	def run_connect() -> None:
		outcome["result"] = service.connect()

	thread = threading.Thread(target=run_connect)
	thread.start()
	thread.join(timeout=5)
	assert not thread.is_alive(), "connect() deadlocked on the service lock via get_connector()"
	assert outcome["result"] is True
	assert service.state() == ConnectionState.CONNECTED
	service.disconnect()


def test_service_reads_do_not_block_during_inflight_send(tmp_path):
	import time

	transport = FakeBrowserTransport(logged_in=True, send_verified=True, send_delay_s=0.3)
	service = _service(tmp_path, transport)
	connector = service.get_connector()
	assert service.connect() is True

	def send() -> None:
		connector.send_message("+919876543210", "hi")

	thread = threading.Thread(target=send)
	thread.start()

	started = time.monotonic()
	assert service.state() == ConnectionState.CONNECTED  # lock discipline: never blocks
	assert service.qr_image() is None
	elapsed = time.monotonic() - started
	assert elapsed < 0.2, f"service read blocked for {elapsed:.3f}s behind a browser command"

	thread.join(timeout=5)
	service.disconnect()


def test_shutdown_timeout_env_maps_to_settings(monkeypatch):
	monkeypatch.setenv("WHATSAPP_DISCONNECT_SHUTDOWN_TIMEOUT_SECONDS", "2.5")
	settings = load_settings()
	assert settings.disconnect_shutdown_timeout_s == 2.5


def test_shutdown_timeout_flows_to_disconnect_and_blocks_recovery(tmp_path):
	transport = FakeBrowserTransport(logged_in=True, close_delay_s=0.6)
	settings = AppSettings(
		whatsapp_session_dir=str(tmp_path / "sessions"),
		disconnect_shutdown_timeout_s=0.15,
	)
	connector = WhatsAppWebConnector(
		FakeTransportFactory(transport),
		session_dir=str(tmp_path / "sessions"),
		command_timeout_s=10.0,
	)
	service = WhatsAppService(settings=settings, connector=connector)
	assert service._disconnect_shutdown_timeout_s == 0.15
	assert service.connect() is True

	connector_ref = service.get_connector()
	executor = connector_ref.executor
	service.disconnect()
	assert service.recovery_required() is True
	assert service.state() == ConnectionState.DISCONNECTED
	assert service.connect() is False  # RECOVERY_BLOCKED: no replacement browser session
	assert "Restart the application" in (service.error() or "")

	if executor is not None and executor._thread is not None:
		executor._thread.join(3.0)  # the abandoned owner thread finishes on its own


def test_service_lifecycle_equivalent_of_process_restart(tmp_path):
	# True subprocess restart is not automated (see Phase 9 report); this is the
	# service-lifecycle equivalent: disconnect -> executor shutdown -> fresh
	# connector -> reconnect -> session lock release/reacquisition.
	session_dir = tmp_path / "sessions"
	factory_a = FreshTransportFactory(make=lambda: FakeBrowserTransport(logged_in=True))
	connector_a = WhatsAppWebConnector(factory_a, session_dir=str(session_dir), command_timeout_s=10.0)
	service_a = WhatsAppService(
		settings=AppSettings(whatsapp_session_dir=str(session_dir)),
		connector=connector_a,
	)
	assert service_a.connect() is True
	executor_a = service_a.get_connector().executor
	transport_a = factory_a.created[0]
	assert transport_a.closed is False

	service_a.disconnect()
	assert transport_a.closed is True
	assert service_a.get_connector().executor is not executor_a  # old executor dropped
	assert executor_a._thread is not None and not executor_a._thread.is_alive()

	lock_path = resolve_path(str(session_dir))
	handle = acquire(lock_path)
	handle.release()  # lock was released by disconnect

	factory_b = FreshTransportFactory(make=lambda: FakeBrowserTransport(logged_in=True))
	connector_b = WhatsAppWebConnector(factory_b, session_dir=str(session_dir), command_timeout_s=10.0)
	service_b = WhatsAppService(
		settings=AppSettings(whatsapp_session_dir=str(session_dir)),
		connector=connector_b,
	)
	assert service_b.connect() is True
	assert service_b.get_connector().executor is not executor_a
	assert factory_b.created[0] is not transport_a
	service_b.disconnect()
	assert service_b.recovery_required() is False
	handle = acquire(lock_path)
	handle.release()


def test_singleton_never_creates_duplicate_sessions_on_rerun(monkeypatch, tmp_path):
	first = get_whatsapp_service()
	second = get_whatsapp_service()
	assert first is second
	reset_whatsapp_service()
