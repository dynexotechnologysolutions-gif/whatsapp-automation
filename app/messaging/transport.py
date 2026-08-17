from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

from app.messaging.base import DeliveryState, SendResult
from app.utils.logger import get_logger

logger = get_logger("app.messaging.transport")


class TransportError(Exception):
	"""Controlled transport failure (browser, network, selector)."""


class TransportSessionLost(TransportError):
	"""The browser/context/page was lost and cannot be recovered."""


@runtime_checkable
class BrowserTransport(Protocol):
	"""Browser seam consumed by ``BrowserExecutor``.

	All Playwright code lives in ``PlaywrightTransport`` and is created on
	the executor's single owner thread. Fake transports in tests implement
	the same operations so no Playwright dependency is ever required.
	"""

	def open(self) -> None: ...
	def load_wa(self) -> None: ...
	def capture_qr(self) -> bytes | None: ...
	def is_logged_in(self) -> bool: ...
	def open_chat(self, phone_digits: str) -> None: ...
	def is_chat_ready(self) -> bool: ...
	def type_message(self, message: str) -> None: ...
	def send_and_verify(self) -> SendResult: ...
	def is_alive(self) -> bool: ...
	def close(self) -> None: ...


# WhatsApp Web is a dynamic SPA. These selectors are deliberately semantic
# (role/data-testid/contenteditable) rather than generated CSS classes and
# are subject to live verification against the current WhatsApp Web UI
# (Phase 8C browser smoke). Unit tests never exercise these.
_SELECTORS = {
	"qr_canvas": 'canvas[aria-label="Scan this QR code"]',
	"chat_search": 'div[contenteditable="true"][data-tab="3"], div[aria-label="Search input textbox"]',
	"chat_search_result": 'div[data-testid="cell-frame-container"]',
	"chat_list": 'div[data-testid="chat-list"], div[aria-label="Chat list"]',
	"chat_input": 'div[contenteditable="true"][data-tab="10"], div[contenteditable="true"][data-tab="9"], div[contenteditable="true"][role="textbox"]',
	"message_out": 'div.message-out',
	"error_banner": 'div[data-testid="alert-title"], span[data-testid="error"]',
}


class PlaywrightTransport:
	"""Real Chromium + WhatsApp Web transport.

	Instantiates Playwright lazily, on the executor's owner thread, so the
	application remains importable and testable without Playwright installed.
	"""

	def __init__(
		self,
		session_dir: str | Path,
		*,
		headless: bool = False,
		load_timeout_s: float = 60.0,
		send_timeout_s: float = 45.0,
	) -> None:
		self._session_dir = Path(session_dir)
		self._headless = headless
		self._load_timeout_s = load_timeout_s
		self._send_timeout_s = send_timeout_s
		self._playwright = None
		self._context = None
		self._page = None

	def _import_playwright(self):
		if self._playwright is not None:
			return self._playwright
		try:
			from playwright.sync_api import Error as PlaywrightError
			from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
			from playwright.sync_api import sync_playwright
		except ModuleNotFoundError as exc:
			raise TransportError("Playwright is not installed. Run: pip install playwright") from exc
		self._playwright = sync_playwright().start()
		self._playwright_error = PlaywrightError
		self._playwright_timeout_error = PlaywrightTimeoutError
		return self._playwright

	@property
	def _context_error_cls(self):
		return self._playwright_error

	def open(self) -> None:
		playwright = self._import_playwright()
		try:
			self._context = playwright.chromium.launch_persistent_context(
				user_data_dir=str(self._session_dir),
				headless=self._headless,
			)
		except self._playwright_error as exc:
			message = str(exc)
			if "Executable doesn't exist" in message or "executable" in message.lower():
				raise TransportError("Chromium not installed. Run: playwright install chromium") from exc
			raise TransportError(f"Unable to launch browser: {message}") from exc
		except (PermissionError, OSError) as exc:
			raise TransportError(f"Session directory is not usable: {self._session_dir}") from exc
		self._page = self._context.pages[0] if self._context.pages else self._context.new_page()

	def load_wa(self) -> None:
		self._require_page()
		try:
			logger.debug("Navigating to WhatsApp Web...")
			self._page.goto(
				"https://web.whatsapp.com",
				timeout=self._load_timeout_s * 1000,
				wait_until="networkidle",
			)
			logger.debug("Navigation complete.")
		except self._playwright_timeout_error as exc:
			raise TransportError("WhatsApp Web unavailable. Check your network.") from exc
		except Exception as exc:
			raise TransportSessionLost(f"Page lost while loading WhatsApp Web: {exc}") from exc

	def capture_qr(self) -> bytes | None:
		self._require_page()
		try:
			canvas = self._page.query_selector(_SELECTORS["qr_canvas"])
			if canvas is None:
				return None
			return canvas.screenshot()
		except Exception as exc:
			raise TransportSessionLost(f"Page lost while capturing QR: {exc}") from exc

	def is_logged_in(self) -> bool:
		self._require_page()
		try:
			logger.debug("Checking for chat list selector...")
			# Increased timeout to 20 seconds to allow for WhatsApp Web initial load
			self._page.wait_for_selector(_SELECTORS["chat_list"], timeout=20000)
			logger.debug("Found chat list!")
			return True
		except self._playwright_timeout_error:
			logger.debug("Chat list not found (login timed out after 20s)")
			return False
		except Exception as exc:
			logger.error("Login check error: %s", exc)
			raise TransportSessionLost(f"Page lost during login check: {exc}") from exc

	def open_chat(self, phone_digits: str) -> None:
		self._require_page()
		# Phase 12: switch to the target chat WITHOUT reloading WhatsApp Web.
		# The in-app search box matches existing contacts by name and phone, so
		# consecutive campaign sends reuse the same loaded page. Only numbers
		# with no existing chat fall back to the /send deep link (a reload).
		if self._try_open_chat_in_app(phone_digits):
			logger.debug("Switched chat in-app for %s", phone_digits)
			return

		url = f"https://web.whatsapp.com/send?phone={phone_digits}"
		logger.debug("whatsapp.chat.deep_link_fallback")  # Redacted URL, digits never logged
		try:
			self._page.goto(url, timeout=self._load_timeout_s * 1000, wait_until="networkidle")
			logger.debug("Navigated to chat URL.")
		except self._playwright_timeout_error as exc:
			raise TransportError("WhatsApp Web unavailable. Check your network.") from exc
		except Exception as exc:
			raise TransportSessionLost(f"Page lost while opening chat: {exc}") from exc

	def _try_open_chat_in_app(self, phone_digits: str) -> bool:
		"""Open an existing chat through WhatsApp Web's search UI, no reload.

		Returns True when the chat was opened on the current page. Any
		selector/timing hiccup falls back to the /send deep link rather than
		failing the send. A genuinely lost page propagates as
		``TransportSessionLost`` so the caller can treat it as a lost session.
		"""
		try:
			search = self._page.locator(_SELECTORS["chat_search"]).first
			search.click()
			search.fill(phone_digits)
			# Allow WhatsApp Web to render the matching conversation rows.
			self._page.wait_for_timeout(800)
			row = self._page.locator(
				f'{_SELECTORS["chat_search_result"]}:has-text("{phone_digits}")'
			).first
			if row.count() == 0:
				logger.debug("No in-app chat found for %s", phone_digits)
				return False
			row.click()
			# Let the conversation panel open before is_chat_ready is checked.
			self._page.wait_for_timeout(1200)
			return True
		except TransportSessionLost:
			raise
		except Exception as exc:
			logger.debug("In-app chat switch unavailable (%s); using deep link", exc)
			return False

	def is_chat_ready(self) -> bool:
		self._require_page()
		try:
			logger.debug("Checking for chat input selector...")
			# Increased timeout to 30 seconds to allow for chat to load
			self._page.wait_for_selector(_SELECTORS["chat_input"], timeout=30000)
			logger.debug("Found chat input!")
			return True
		except self._playwright_timeout_error:
			logger.debug("Chat input not found (timed out after 30s)")
			return False
		except Exception as exc:
			logger.error("Chat ready error: %s", exc)
			raise TransportSessionLost(f"Page lost while waiting for chat input: {exc}") from exc

	def type_message(self, message: str) -> None:
		self._require_page()
		try:
			box = self._page.locator(_SELECTORS["chat_input"]).first
			box.click()
			logger.debug("Typing message...")
			box.fill(message)
			# Small delay to ensure WhatsApp handles the filled message
			self._page.wait_for_timeout(3000) 
		except Exception as exc:
			raise TransportSessionLost(f"Page lost while typing message: {exc}") from exc

	def send_and_verify(self) -> SendResult:
		self._require_page()
		try:
			logger.debug("Pressing Enter...")
			# Press Enter to send
			self._page.keyboard.press("Enter")
			
			# Wait briefly for UI to react
			self._page.wait_for_timeout(3000)
			
			timeout_ms = self._send_timeout_s * 1000
			
			try:
				# Signal A: Message bubble
				# Signal B: Composer clear
				self._page.wait_for_function(
f'''() => {{
					const composer = document.querySelector('{_SELECTORS["chat_input"]}');
					const message = document.querySelector('{_SELECTORS["message_out"]}');
					return (composer && composer.innerText.trim() === "") || message;
				}}''',
					timeout=timeout_ms
				)
				logger.debug("Submission confirmed (Composer clear or Message bubble found)")
				return SendResult(success=True, delivery_state=DeliveryState.CONFIRMED)
			except self._playwright_timeout_error:
				logger.debug("Confirmation timed out.")
				# Debugging: log composer text and bubble presence
				content = self._page.evaluate(f'''() => {{
					const composer = document.querySelector('{_SELECTORS["chat_input"]}');
					const message = document.querySelector('{_SELECTORS["message_out"]}');
					return {{
						composerText: composer ? composer.innerText : "NULL",
						messageFound: !!message
					}};
				}}''')
				logger.debug("Confirmation timed out; message bubble found: %s", content['messageFound'])
				banner = self._page.query_selector(_SELECTORS["error_banner"])
				if banner is not None:
					error_text = banner.inner_text()
					logger.debug("Error banner detected: %s", error_text)
					return SendResult(success=False, error=error_text, delivery_state=DeliveryState.FAILED)
				
				# Ambiguous case: Send action completed but no confirmation
				return SendResult(
					success=False, 
					error="Send action completed but WhatsApp confirmation could not be observed.",
					delivery_state=DeliveryState.UNKNOWN
				)
		except Exception as exc:
			logger.debug("Error during send: %s", exc)
			raise TransportSessionLost(f"Page lost while sending message: {exc}") from exc

	def is_alive(self) -> bool:
		if self._page is None:
			return False
		try:
			ready = self._page.evaluate("() => document.readyState")
			return ready in ("interactive", "complete")
		except Exception:
			return False

	def close(self) -> None:
		if self._context is not None:
			try:
				self._context.close()
			except Exception:
				pass
			self._context = None
			self._page = None
		if self._playwright is not None:
			try:
				self._playwright.stop()
			except Exception:
				pass
			self._playwright = None

	def _require_page(self) -> None:
		if self._page is None:
			raise TransportSessionLost("Browser page is not open")

