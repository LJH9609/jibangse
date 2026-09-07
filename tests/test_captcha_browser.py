"""Offline regressions for wetax/captcha_browser.py: local HTML fixtures only,
never connects to Wetax or any external CAPTCHA-solving service."""
import base64
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wetax import captcha_browser as cb  # noqa: E402

# Smallest valid 1x1 PNG.
_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_PNG_BYTES = base64.b64decode(_PNG_B64)


def _captcha_html(answer="AB12"):
    return f"""
    <div>
      <img id="imgCaptcha" src="data:image/png;base64,{_PNG_B64}">
      <span>새로고침</span>
      <input id="txtCaptcha" type="text">
      <button id="btnConfirm"
              onclick="if(document.getElementById('txtCaptcha').value === '{answer}')
                       document.getElementById('success').style.display='block'">확인</button>
      <div id="success" style="display:none">OK</div>
    </div>
    """


class CaptchaBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch(headless=True, channel="chrome")
        except Exception:
            try:
                cls.browser = cls.playwright.chromium.launch(headless=True)
            except Exception:
                cls.playwright.stop()
                raise

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.context = self.browser.new_context()
        self.page = self.context.new_page()
        self.page.set_content(_captcha_html())

    def tearDown(self):
        self.context.close()

    def test_finds_image_bytes_from_data_uri(self):
        self.assertEqual(cb.find_captcha_image(self.page), _PNG_BYTES)

    def test_finds_input_next_to_refresh_text(self):
        loc = cb.find_captcha_input(self.page)
        self.assertIsNotNone(loc)
        self.assertEqual(loc.get_attribute("id"), "txtCaptcha")

    def test_refresh_click_hits_element_near_refresh_text(self):
        self.page.evaluate("document.querySelector('span').onclick = () => window.__refreshed = true")
        self.assertTrue(cb.click_captcha_refresh(self.page))
        self.assertTrue(self.page.evaluate("window.__refreshed"))

    def test_confirm_click_triggers_verification_next_to_marked_input(self):
        cb.find_captcha_input(self.page)
        self.page.fill("#txtCaptcha", "AB12")
        self.assertTrue(cb.click_captcha_confirm(self.page))
        self.assertTrue(self.page.locator("#success").is_visible())

    def test_solve_and_fill_end_to_end_with_stubbed_solver(self):
        fake_solver = type("Solver", (), {
            "get_available_methods": lambda self: ["Fake"],
            "solve": lambda self, image_data: "AB12",
        })()
        with patch.object(cb, "CaptchaSolver", return_value=fake_solver):
            ok = cb.solve_and_fill_captcha(
                self.page,
                check_success=lambda: self.page.locator("#success").is_visible(),
                log=lambda *_: None,
            )
        self.assertTrue(ok)

    def test_solve_and_fill_retries_with_refresh_when_answer_never_matches(self):
        self.page.evaluate("document.querySelector('span').onclick = () => window.__refreshes = (window.__refreshes||0)+1")
        fake_solver = type("Solver", (), {
            "get_available_methods": lambda self: ["Fake"],
            "solve": lambda self, image_data: "WRONG",
        })()
        with patch.object(cb, "CaptchaSolver", return_value=fake_solver):
            ok = cb.solve_and_fill_captcha(
                self.page,
                check_success=lambda: self.page.locator("#success").is_visible(),
                log=lambda *_: None,
                max_attempts=3,
            )
        self.assertFalse(ok)
        self.assertGreaterEqual(self.page.evaluate("window.__refreshes || 0"), 1)

    def test_solve_and_fill_returns_false_when_no_method_available(self):
        fake_solver = type("Solver", (), {"get_available_methods": lambda self: []})()
        with patch.object(cb, "CaptchaSolver", return_value=fake_solver):
            ok = cb.solve_and_fill_captcha(
                self.page,
                check_success=lambda: False,
                log=lambda *_: None,
            )
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
