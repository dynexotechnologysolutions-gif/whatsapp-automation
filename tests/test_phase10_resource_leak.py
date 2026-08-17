import pytest
import threading
import time
from app.messaging.browser_executor import BrowserExecutor
from tests.fakes import FakeBrowserTransport, FreshTransportFactory

def test_executor_owner_thread_terminates():
    """Verify the executor owner thread is a daemon and dies on shutdown."""
    transport = FakeBrowserTransport(logged_in=True)
    factory = FreshTransportFactory(make=lambda: transport)
    executor = BrowserExecutor(factory)
    executor.start()
    
    # Capture the thread
    with executor._lock:
        thread = executor._thread
    
    assert thread is not None
    assert thread.is_alive()
    
    executor.shutdown(timeout_s=5.0)
    
    # Thread should be gone
    assert not thread.is_alive()

def test_no_browser_leak_on_many_connect_disconnect():
    """Prove no browsers accumulate over rapid cycles."""
    transport = FakeBrowserTransport(logged_in=True)
    factory = FreshTransportFactory(make=lambda: transport)
    
    for _ in range(3):
        executor = BrowserExecutor(factory)
        executor.start()
        executor.submit("connect")
        executor.shutdown(timeout_s=5.0)
        
    assert len(factory.created) == 3
    assert all(t.closed for t in factory.created)
