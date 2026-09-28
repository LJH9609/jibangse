"""Offline regressions for wetax/captcha_browser.py: local HTML fixtures only,
never connects to Wetax or any external CAPTCHA-solving service.

The fixture mirrors the real Wetax markup (.captcha-area / #captchaImage /
#captchaAnswer / #btnCaptchaRefresh) observed on /etq/etp/epi/E070101M01.do."""
import base64
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wetax import captcha_browser as cb  # noqa: E402

# Smallest valid 1x1 PNG.
_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_PNG_BYTES = base64.b64decode(_PNG_B64)
_ANSWER = "615678"


def _captcha_html(answer=_ANSWER, img_src=f"data:image/png;base64,{_PNG_B64}", refresh_js=""):
    return f"""
    <div id="layer">
      <div class="captcha-area">
        <div class="top">
          <div class="img-area">
            <img id="captchaImage" src="{img_src}" alt="captcha" style="width:200px;height:60px">
          </div>
          <div class="btn-area">
            <button id="btnCaptchaRefresh" type="button" class="button"
                    onclick="window.__refreshes=(window.__refreshes||0)+1;{refresh_js}">새로고침</button>
            <button id="btnCaptchaVoice" type="button" class="button">음성듣기</button>
          </div>
        </div>
        <input id="captchaAnswer" type="text" class="input-text">
      </div>
      <button type="button" id="btnConfirm"
              onclick="if(document.getElementById('captchaAnswer').value === '{answer}')
                         document.getElementById('success').style.display='block';
                       else window.__wrong=(window.__wrong||0)+1;">확인</button>
      <div id="success" style="display:none">OK</div>
    </div>
    """


def _fake_solver(answer):
    return type("Solver", (), {
        "get_available_methods": lambda self: ["Fake"],
        "solve": lambda self, image_data, check_stop=None: answer,
    })()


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

    # -- element discovery --------------------------------------------------
    def test_finds_image_bytes_from_data_uri(self):
        self.assertEqual(cb.find_captcha_image(self.page), _PNG_BYTES)

    def test_http_image_is_screenshotted_not_redownloaded(self):
        """Re-requesting /etq/captcha/image.do would issue a *new* CAPTCHA, so the
        element must be captured from the screen instead of fetched again."""
        hits = []
        # 200x60 white PNG served from a fake origin.
        from io import BytesIO
        from PIL import Image
        buf = BytesIO()
        Image.new("RGB", (200, 60), "white").save(buf, "PNG")
        png = buf.getvalue()

        def handler(route, request):
            hits.append(request.url)
            route.fulfill(status=200, content_type="image/png", body=png)

        self.page.route("**/etq/captcha/image.do*", handler)
        self.page.set_content(_captcha_html(img_src="http://wetax.test/etq/captcha/image.do"))
        self.page.wait_for_function("document.getElementById('captchaImage').complete")
        self.assertEqual(len(hits), 1)
        data = cb.find_captcha_image(self.page)
        self.assertIsNotNone(data)
        self.assertTrue(data.startswith(b"\x89PNG"))
        self.assertEqual(len(hits), 1, "image src must not be fetched a second time")

    def test_finds_input_by_wetax_id(self):
        loc = cb.find_captcha_input(self.page)
        self.assertIsNotNone(loc)
        self.assertEqual(loc.get_attribute("id"), "captchaAnswer")

    def test_finds_input_next_to_refresh_text_without_ids(self):
        self.page.set_content(f"""
        <div>
          <img src="data:image/png;base64,{_PNG_B64}">
          <span>새로고침</span>
          <input id="txtCaptcha" type="text">
        </div>""")
        loc = cb.find_captcha_input(self.page)
        self.assertIsNotNone(loc)
        self.assertEqual(loc.get_attribute("id"), "txtCaptcha")

    def test_finds_captcha_inside_iframe(self):
        inner = _captcha_html().replace('"', "&quot;")
        self.page.set_content(f'<p>outer</p><iframe id="pop" srcdoc="{inner}"></iframe>')
        self.page.wait_for_selector("iframe#pop")
        frame = self.page.frame_locator("iframe#pop").locator("#captchaAnswer")
        frame.wait_for(state="visible")
        scope = cb.find_captcha_scope(self.page)
        self.assertIsNot(scope, self.page)
        self.assertEqual(cb.find_captcha_image(scope), _PNG_BYTES)
        self.assertEqual(cb.find_captcha_input(scope).get_attribute("id"), "captchaAnswer")

    # -- buttons ------------------------------------------------------------
    def test_refresh_clicks_wetax_button_and_waits_for_new_src(self):
        refresh_js = "document.getElementById('captchaImage').src='data:image/png;base64,{}?2';".format(_PNG_B64)
        self.page.set_content(_captcha_html(refresh_js=refresh_js))
        self.assertTrue(cb.click_captcha_refresh(self.page, wait_ms=1500))
        self.assertEqual(self.page.evaluate("window.__refreshes"), 1)
        self.assertTrue(self.page.evaluate("document.getElementById('captchaImage').src.endsWith('?2')"))

    def test_refresh_falls_back_to_text_heuristic(self):
        self.page.set_content(f"""
        <div>
          <img src="data:image/png;base64,{_PNG_B64}">
          <span onclick="window.__refreshed = true">새로고침</span>
          <input id="txtCaptcha" type="text">
        </div>""")
        self.assertTrue(cb.click_captcha_refresh(self.page, wait_ms=300))
        self.assertTrue(self.page.evaluate("window.__refreshed"))

    def test_confirm_click_prefers_button_near_input_over_other_confirm_buttons(self):
        self.page.set_content("<button id='decoy' onclick='window.__decoy=true'>확인</button>" + _captcha_html())
        cb.find_captcha_input(self.page)
        self.page.fill("#captchaAnswer", _ANSWER)
        self.assertTrue(cb.click_captcha_confirm(self.page))
        self.assertTrue(self.page.locator("#success").is_visible())
        self.assertIsNone(self.page.evaluate("window.__decoy"))

    def test_confirm_never_clicks_refresh_or_voice_buttons(self):
        html = _captcha_html().replace('id="btnConfirm"', 'id="btnConfirm" style="display:none"')
        self.page.set_content(html)
        loc = cb.find_captcha_input(self.page)
        loc.fill(_ANSWER)
        cb.click_captcha_confirm(self.page, loc)   # falls back to Enter, must not "refresh"
        self.assertIsNone(self.page.evaluate("window.__refreshes"))

    def test_confirm_never_clicks_unrelated_confirm_button_elsewhere_on_page(self):
        # 발급신청 화면의 다른 [확인](예: 발급 확인)을 CAPTCHA 확인으로 착각하면 안 된다.
        html = _captcha_html().replace('id="btnConfirm"', 'id="btnConfirm" style="display:none"')
        self.page.set_content(html + "<button id='issue' onclick='window.__issued=true'>확인</button>")
        loc = cb.find_captcha_input(self.page)
        loc.fill(_ANSWER)
        self.assertTrue(cb.click_captcha_confirm(self.page, loc))   # Enter 로 대신한다
        self.assertIsNone(self.page.evaluate("window.__issued"))

    def test_stop_request_during_solving_is_propagated(self):
        class Stop(Exception):
            pass

        solver = type("Solver", (), {
            "get_available_methods": lambda self: ["Fake"],
            "solve": lambda self, image_data, check_stop=None: check_stop(),
        })()
        with patch.object(cb, "get_solver", return_value=solver):
            calls = []

            def stop_on_solve():
                calls.append(1)
                if len(calls) > 1:   # 시도 시작 확인은 통과, 풀이 중에 중지
                    raise Stop()

            with self.assertRaises(Stop):
                cb.solve_and_fill_captcha(self.page, check_success=lambda: False,
                                          log=lambda *_: None, check_stop=stop_on_solve)

    def test_dismiss_alert_layer_closes_wetax_popup_and_returns_message(self):
        self.page.evaluate("""() => {
            const d = document.createElement('div');
            d.id = 'divAlertPop'; d.className = 'layer-info';
            d.innerHTML = '<p class="msg">자동입력방지문자(이)가 올바르지 않습니다.</p>'
                        + '<a href="#" class="button" onclick="this.closest(\\'#divAlertPop\\').style.display=\\'none\\'">확인</a>';
            document.body.appendChild(d);
        }""")
        msg = cb.dismiss_alert_layer(self.page)
        self.assertIn("올바르지", msg)
        self.assertFalse(self.page.locator("#divAlertPop").is_visible())
        self.assertIsNone(cb.dismiss_alert_layer(self.page))

    # -- end-to-end ---------------------------------------------------------
    def test_solve_and_fill_end_to_end_with_stubbed_solver(self):
        with patch.object(cb, "get_solver", return_value=_fake_solver(_ANSWER)):
            ok = cb.solve_and_fill_captcha(
                self.page,
                check_success=lambda: self.page.locator("#success").is_visible(),
                log=lambda *_: None,
            )
        self.assertTrue(ok)
        self.assertEqual(self.page.input_value("#captchaAnswer"), _ANSWER)

    def test_solve_and_fill_retries_with_refresh_when_answer_never_matches(self):
        with patch.object(cb, "get_solver", return_value=_fake_solver("000000")):
            ok = cb.solve_and_fill_captcha(
                self.page,
                check_success=lambda: self.page.locator("#success").is_visible(),
                log=lambda *_: None,
                max_attempts=2,
                success_wait_ms=500,
            )
        self.assertFalse(ok)
        self.assertGreaterEqual(self.page.evaluate("window.__refreshes || 0"), 1)
        self.assertGreaterEqual(self.page.evaluate("window.__wrong || 0"), 1)

    def test_solve_and_fill_retries_immediately_on_wrong_answer_alert(self):
        """A native alert('...올바르지 않습니다') from the site must short-circuit the
        success wait and trigger a refresh instead of waiting the full timeout."""
        html = _captcha_html().replace(
            "else window.__wrong=(window.__wrong||0)+1;",
            "else alert('자동입력방지문자(이)가 올바르지 않습니다.');")
        self.page.set_content(html)
        logs = []
        with patch.object(cb, "get_solver", return_value=_fake_solver("000000")):
            ok = cb.solve_and_fill_captcha(
                self.page,
                check_success=lambda: self.page.locator("#success").is_visible(),
                log=logs.append,
                max_attempts=1,
                success_wait_ms=10000,
            )
        self.assertFalse(ok)
        self.assertTrue(any("올바르지" in line for line in logs), logs)

    def test_solve_and_fill_rejects_answers_that_are_not_six_digits(self):
        with patch.object(cb, "get_solver", return_value=_fake_solver("AB12")):
            ok = cb.solve_and_fill_captcha(
                self.page,
                check_success=lambda: self.page.locator("#success").is_visible(),
                log=lambda *_: None,
                max_attempts=1,
                success_wait_ms=200,
            )
        self.assertFalse(ok)
        self.assertEqual(self.page.input_value("#captchaAnswer"), "")

    def test_wrong_answer_in_iframe_dismisses_parent_alert_and_retries(self):
        inner = _captcha_html().replace(
            "else window.__wrong=(window.__wrong||0)+1;",
            "else parent.document.getElementById('divAlertPop').style.display='block';"
        ).replace('"', '&quot;')
        self.page.set_content(f'''<iframe srcdoc="{inner}" style="width:600px;height:300px"></iframe>
            <div id="divAlertPop" style="display:none;position:fixed;inset:0;background:white">
              <p>자동입력방지문자가 올바르지 않습니다.</p>
              <button onclick="this.parentElement.style.display='none'">확인</button>
            </div>''')
        frame = self.page.frame_locator('iframe')
        frame.locator('#captchaAnswer').wait_for(state='visible')
        solver = Mock()
        solver.get_available_methods.return_value = ['Fake']
        solver.solve.side_effect = ['000000', _ANSWER]
        with patch.object(cb, 'get_solver', return_value=solver):
            ok = cb.solve_and_fill_captcha(
                self.page, lambda: frame.locator('#success').is_visible(),
                max_attempts=2, success_wait_ms=250, log=lambda *_: None)
        self.assertTrue(ok)
        self.assertEqual(solver.solve.call_count, 2)
        self.assertFalse(self.page.locator('#divAlertPop').is_visible())

    def test_solve_and_fill_returns_false_when_no_method_available(self):
        fake_solver = type("Solver", (), {"get_available_methods": lambda self: []})()
        with patch.object(cb, "get_solver", return_value=fake_solver):
            ok = cb.solve_and_fill_captcha(
                self.page,
                check_success=lambda: False,
                log=lambda *_: None,
            )
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
