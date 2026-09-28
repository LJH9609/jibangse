"""Offline regressions for wetax/captcha.py (image preparation, answer normalisation).

The OCR regression at the bottom runs only when PaddleOCR/ddddocr are installed
(Python 3.12) and uses real Wetax CAPTCHA images stored under tests/fixtures."""
import os
import sys
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wetax import captcha  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "wetax_captcha"


def _rgba_png_black_text_on_transparent():
    """Mimic the real Wetax CAPTCHA: black glyph pixels on a fully transparent background."""
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (200, 60), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 10, 60, 50], fill=(0, 0, 0, 255))          # "glyph"
    draw.line([0, 30, 200, 30], fill=(255, 0, 0, 255), width=2)      # red strike-through
    buf = BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


class AnswerFormatTests(unittest.TestCase):
    def test_normalize_keeps_digits_and_fixes_common_confusions(self):
        with patch.dict(os.environ, {"CAPTCHA_DIGITS_ONLY": "1"}):
            self.assertEqual(captcha.normalize_answer(" 6l5 O78 "), "615078")
            self.assertEqual(captcha.normalize_answer("8582O4"), "858204")
            self.assertEqual(captcha.normalize_answer("70-39_3"), "70393")
            self.assertEqual(captcha.normalize_answer(None), "")

    def test_valid_answer_requires_exactly_six_digits_by_default(self):
        with patch.dict(os.environ, {"CAPTCHA_DIGITS_ONLY": "1", "CAPTCHA_ANSWER_LENGTH": "6"}):
            self.assertTrue(captcha.is_valid_answer("615678"))
            self.assertFalse(captcha.is_valid_answer("61567"))
            self.assertFalse(captcha.is_valid_answer("6156789"))
            self.assertFalse(captcha.is_valid_answer("61567A"))
            self.assertFalse(captcha.is_valid_answer(""))
            self.assertFalse(captcha.is_valid_answer(None))

    def test_alnum_mode_can_be_enabled_for_other_sites(self):
        with patch.dict(os.environ, {"CAPTCHA_DIGITS_ONLY": "0", "CAPTCHA_ANSWER_LENGTH": "0"}):
            self.assertEqual(captcha.normalize_answer("7k3 p9"), "7K3P9")
            self.assertTrue(captcha.is_valid_answer("7K3P9"))
            self.assertFalse(captcha.is_valid_answer("7K3"))


class ImagePreparationTests(unittest.TestCase):
    def test_transparent_background_is_flattened_to_white(self):
        import numpy as np
        img = captcha.prepare_image(_rgba_png_black_text_on_transparent())
        arr = np.asarray(img)
        self.assertEqual(img.mode, "RGB")
        self.assertEqual(tuple(arr[0, 0]), (255, 255, 255), "transparent corner must become white")
        self.assertEqual(tuple(arr[20, 40]), (0, 0, 0), "glyph pixels must stay black")

    def test_strip_color_lines_removes_red_line_but_keeps_glyph(self):
        import numpy as np
        img = captcha.strip_color_lines(captcha.prepare_image(_rgba_png_black_text_on_transparent()))
        arr = np.asarray(img)
        self.assertEqual(tuple(arr[30, 150]), (255, 255, 255), "red line pixel must be erased")
        self.assertEqual(tuple(arr[20, 40]), (0, 0, 0))

    def test_upscale_adds_white_padding(self):
        img = captcha.upscale(captcha.prepare_image(_rgba_png_black_text_on_transparent()), factor=2, pad=10)
        self.assertEqual(img.size, (200 * 2 + 20, 60 * 2 + 20))

    def test_debug_image_is_written_to_configured_dir(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"CAPTCHA_DEBUG_DIR": tmp}):
                path = captcha.save_debug_image(captcha.prepare_image(_rgba_png_black_text_on_transparent()))
            self.assertTrue(path and os.path.exists(path))


class SolverSelectionTests(unittest.TestCase):
    def test_solver_returns_first_method_whose_answer_has_valid_format(self):
        class Bad(captcha.CaptchaMethod):
            def is_available(self): return True
            def solve(self, image_data): return "12345"      # 5 digits -> rejected

        class Good(captcha.CaptchaMethod):
            def is_available(self): return True
            def solve(self, image_data): return "615678"

        with patch.dict(os.environ, {"CAPTCHA_METHOD": "none", "CAPTCHA_DIGITS_ONLY": "1",
                                     "CAPTCHA_ANSWER_LENGTH": "6"}):
            solver = captcha.CaptchaSolver()
            solver.methods = [Bad(), Good()]
            self.assertEqual(solver.solve(b""), "615678")
            solver.methods = [Bad()]
            self.assertIsNone(solver.solve(b""))


class StopDuringSolveTests(unittest.TestCase):
    class Stop(Exception):
        pass

    def _two_captcha(self):
        method = captcha.TwoCaptchaMethod(api_key="test-key", timeout=20, retry=3)
        response = Mock()
        response.json.return_value = {"status": 1, "request": "ID1"}
        method.requests = Mock()
        method.requests.post.return_value = response
        method.requests.get.side_effect = AssertionError("polling must not start after stop")
        return method

    def test_two_captcha_uses_https(self):
        self.assertTrue(captcha.TwoCaptchaMethod(api_key="k").base_url.startswith("https://"))

    def test_stop_interrupts_two_captcha_wait_quickly(self):
        import time
        method = self._two_captcha()
        start = time.time()
        calls = []

        def check_stop():
            calls.append(1)
            if len(calls) > 3:
                raise self.Stop()

        with patch.dict(os.environ, {"CAPTCHA_METHOD": "none"}):
            solver = captcha.CaptchaSolver()
        solver.methods = [method]
        with self.assertRaises(self.Stop):
            solver.solve(b"not-an-image", check_stop=check_stop)
        self.assertLess(time.time() - start, 2)
        method.requests.get.assert_not_called()

    def test_methods_without_stop_parameter_still_work(self):
        class Plain(captcha.CaptchaMethod):
            def is_available(self): return True
            def solve(self, image_data): return "615678"

        with patch.dict(os.environ, {"CAPTCHA_METHOD": "none", "CAPTCHA_DIGITS_ONLY": "1",
                                     "CAPTCHA_ANSWER_LENGTH": "6"}):
            solver = captcha.CaptchaSolver()
            solver.methods = [Plain()]
            self.assertEqual(solver.solve(b"", check_stop=lambda: None), "615678")


@unittest.skipUnless(FIXTURES.exists(), "no real CAPTCHA fixtures")
class RealWetaxCaptchaOcrTests(unittest.TestCase):
    """Real Wetax images (file name == correct answer). Skipped when no OCR engine is installed."""

    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, {"CAPTCHA_METHOD": "auto", "TWOCAPTCHA_API_KEY": "",
                                     "CAPTCHA_DIGITS_ONLY": "1", "CAPTCHA_ANSWER_LENGTH": "6"}):
            cls.solver = captcha.CaptchaSolver()
        if not cls.solver.get_available_methods():
            raise unittest.SkipTest("no local OCR engine installed (run with py -3.12)")

    def test_recognises_most_real_captchas(self):
        files = sorted(FIXTURES.glob("*.png"))
        self.assertTrue(files)
        correct = 0
        results = {}
        for f in files:
            with patch.dict(os.environ, {"CAPTCHA_DIGITS_ONLY": "1", "CAPTCHA_ANSWER_LENGTH": "6"}):
                answer = self.solver.solve(f.read_bytes())
            results[f.stem] = answer
            if answer == f.stem:
                correct += 1
        # 6 fixtures; the engines together read all of them at the time of writing.
        self.assertGreaterEqual(correct, len(files) - 2, results)


if __name__ == "__main__":
    unittest.main()
