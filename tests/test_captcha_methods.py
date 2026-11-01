"""풀이 수단별 분기를 가짜 모듈로 확인한다(2CAPTCHA·PaddleOCR·ddddocr·선택 순서).

2CAPTCHA에 접속하지 않는다: requests 대신 응답을 미리 정한 가짜 객체를 넣는다.
PaddleOCR·ddddocr도 설치 여부와 관계없이 sys.modules의 가짜 모듈로 대신한다.
이미지는 PIL로 만든 합성 그림이다.
"""
import base64
import itertools
import os
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wetax import captcha  # noqa: E402

# numpy·PIL은 가짜 모듈을 넣는 patch.dict(sys.modules) 밖에서 미리 불러 둔다.
# 안에서 처음 불러오면 정리 때 sys.modules에서 빠지고, numpy는 같은 프로세스에서
# 다시 불러올 수 없어 이후 시험이 실패한다. 둘 다 선택 설치라(docs/operations.md)
# 없으면 OCR 시험만 건너뛰고, 2CAPTCHA·풀이기 시험은 그대로 돈다.
try:
    import numpy  # noqa: E402,F401
    from PIL import Image  # noqa: E402,F401
    HAS_IMAGE_LIBS = True
except ImportError:
    HAS_IMAGE_LIBS = False


def png_bytes():
    if not HAS_IMAGE_LIBS:
        # 2CAPTCHA는 이미지 전처리 실패 시 원본 bytes를 그대로 보낸다.
        return b'\x89PNG synthetic'
    from PIL import Image
    buf = BytesIO()
    Image.new('RGB', (40, 12), 'white').save(buf, 'PNG')
    return buf.getvalue()


class Response:
    def __init__(self, payload, error=None):
        self.payload, self.error = payload, error

    def raise_for_status(self):
        if self.error:
            raise self.error

    def json(self):
        return self.payload


class FakeRequests:
    """post(업로드)·get(결과 조회) 응답을 차례로 돌려주는 가짜 requests."""

    def __init__(self, uploads, polls=()):
        self.uploads, self.polls = list(uploads), list(polls)
        self.posts, self.gets = [], []

    def post(self, url, data=None, timeout=None):
        self.posts.append((url, data))
        item = self.uploads.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def get(self, url, params=None, timeout=None):
        self.gets.append((url, params))
        return self.polls.pop(0)


def two_captcha(fake, timeout=20, retry=3):
    method = captcha.TwoCaptchaMethod(api_key='TEST-KEY', timeout=timeout, retry=retry)
    method.requests = fake
    return method


class TwoCaptchaTests(unittest.TestCase):
    """코드가 가정한 응답 형식을 그대로 따른다.

    업로드: status == 0 이면 성공, 문제 ID는 'captcha' 키(그 밖의 status는 실패로 보고 재시도).
    조회: status 0 + is_captcha 1 = 풀이 중, status 0 그 밖 = 인식 실패, 255 = 품질 오류,
    나머지는 'request'를 정답으로 읽는다. 이 형식이 실제 2CAPTCHA 응답과 맞는지는
    이 시험이 판단하지 않는다(PR 본문·findings 참고).
    """

    def setUp(self):
        # 3초 폴링 대기를 없앤다(중지 확인 함수는 그대로 호출).
        patcher = patch.object(captcha, '_sleep', lambda seconds, check: check())
        patcher.start()
        self.addCleanup(patcher.stop)
        env = patch.dict(os.environ, {}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        for key in ('CAPTCHA_ANSWER_LENGTH', 'CAPTCHA_DIGITS_ONLY'):
            os.environ.pop(key, None)

    def test_success_after_pending_poll(self):
        fake = FakeRequests(
            [Response({'status': 0, 'captcha': 'ID1'})],
            [Response({'status': 0, 'is_captcha': 1}),           # 아직 풀이 중
             Response({'status': 1, 'request': 'O1234S'})])      # O→0, S→5 보정
        self.assertEqual(two_captcha(fake).solve(png_bytes()), '012345')
        url, data = fake.posts[0]
        self.assertEqual(url, 'https://2captcha.com/api/upload')
        # 기본(숫자 6자리) 조건을 업로드 옵션으로 함께 보낸다
        self.assertEqual((data['numeric'], data['min_len'], data['max_len']), (1, 6, 6))
        self.assertEqual(data['method'], 'base64')
        base64.b64decode(data['base64'])                         # 올바른 base64
        self.assertEqual(fake.gets[0][1]['captcha'], 'ID1')
        self.assertEqual(len(fake.gets), 2)

    def test_upload_rejected_retries_then_gives_up(self):
        fake = FakeRequests([Response({'status': 1, 'request': 'ERROR'})] * 3)
        self.assertIsNone(two_captcha(fake, retry=3).solve(png_bytes()))
        self.assertEqual(len(fake.posts), 3)
        self.assertEqual(fake.gets, [])

    def test_unsolvable_and_quality_error_move_to_next_attempt(self):
        fake = FakeRequests(
            [Response({'status': 0, 'captcha': 'A'}), Response({'status': 0, 'captcha': 'B'})],
            [Response({'status': 0, 'is_captcha': 0}),            # 인식 실패
             Response({'status': 255})])                          # 품질 오류
        self.assertIsNone(two_captcha(fake, retry=2).solve(png_bytes()))
        self.assertEqual([g[1]['captcha'] for g in fake.gets], ['A', 'B'])

    def test_network_error_is_retried(self):
        fake = FakeRequests([ConnectionError('offline'),
                             Response({}, error=RuntimeError('HTTP 500')),
                             Response({'status': 0, 'captcha': 'C'})],
                            [Response({'status': 1, 'request': '654321'})])
        self.assertEqual(two_captcha(fake, retry=3).solve(png_bytes()), '654321')
        self.assertEqual(len(fake.posts), 3)

    def test_zero_timeout_never_polls(self):
        fake = FakeRequests([Response({'status': 0, 'captcha': 'D'})])
        self.assertIsNone(two_captcha(fake, timeout=0, retry=1).solve(png_bytes()))
        self.assertEqual(fake.gets, [])

    def test_empty_answer_keeps_polling_until_deadline(self):
        # request가 비면(정답 없음) 같은 시도 안에서 다시 조회한다. timeout을 지나면 끝.
        fake = FakeRequests([Response({'status': 0, 'captcha': 'E'})],
                            [Response({'status': 1, 'request': '---'})])
        method = two_captcha(fake, timeout=5, retry=1)
        # 시계: deadline 계산(0) → 첫 비교(0, 조회) → 다음 비교부터 10초(마감 지남)
        clock = itertools.chain([0, 0], itertools.repeat(10))
        with patch.object(captcha.time, 'time', lambda: next(clock)):
            self.assertIsNone(method.solve(png_bytes()))
        self.assertEqual(len(fake.gets), 1)

    def test_legacy_in_php_style_upload_is_treated_as_failure(self):
        # status 1 + request(ID) 형식(구 in.php 방식) 응답은 위 규칙상 업로드 실패다.
        # 조회를 시작하지 않고 retry 횟수만큼 다시 올린 뒤 None.
        fake = FakeRequests([Response({'status': 1, 'request': 'ID1'})] * 2)
        self.assertIsNone(two_captcha(fake, retry=2).solve(png_bytes()))
        self.assertEqual((len(fake.posts), fake.gets), (2, []))

    def test_without_api_key_or_requests(self):
        with patch.dict(os.environ, {'TWOCAPTCHA_API_KEY': ''}):
            method = captcha.TwoCaptchaMethod()
        self.assertFalse(method.is_available())
        self.assertIsNone(method.solve(png_bytes()))
        with patch.dict(sys.modules, {'requests': None}):
            method = captcha.TwoCaptchaMethod(api_key='K')
        self.assertIsNone(method.requests)
        self.assertFalse(method.is_available())

    def test_free_format_mode_sends_no_length_options(self):
        os.environ['CAPTCHA_ANSWER_LENGTH'] = '0'
        os.environ['CAPTCHA_DIGITS_ONLY'] = '0'
        fake = FakeRequests([Response({'status': 0, 'captcha': 'F'})],
                            [Response({'status': 1, 'request': 'ab12'})])
        self.assertEqual(two_captcha(fake).solve(b'not an image'), 'AB12')
        data = fake.posts[0][1]
        for key in ('numeric', 'min_len', 'max_len'):
            self.assertNotIn(key, data)


class AnswerSettingTests(unittest.TestCase):
    def test_answer_length_env(self):
        cases = [('6', '123456', True), ('6', '12345', False), ('abc', '123456', True),
                 ('0', '1234', True), ('0', '123456789', False), ('0', '123', False)]
        for env, answer, expected in cases:
            with self.subTest(env=env, answer=answer), \
                    patch.dict(os.environ, {'CAPTCHA_ANSWER_LENGTH': env,
                                            'CAPTCHA_DIGITS_ONLY': '1'}):
                self.assertEqual(captcha.is_valid_answer(answer), expected)

    def test_python_version_hint(self):
        hint = captcha.python_version_hint()
        if sys.version_info >= (3, 13):
            self.assertIn('py -3.12', hint)
        else:
            self.assertIn('pip install', hint)


def fake_paddle(rec_texts=None, rec_fails_with_model=True, pipeline=None,
                pipeline_type_errors=1):
    """TextRecognition·PaddleOCR 생성자의 버전 차이(인자 거부)까지 흉내 낸다."""
    module = ModuleType('paddleocr')
    calls = {'rec': [], 'pipe': []}

    class TextRecognition:
        def __init__(self, **kwargs):
            calls['rec'].append(kwargs)
            if rec_fails_with_model and 'model_name' in kwargs:
                raise RuntimeError('model download blocked')

        def predict(self, array):
            return [{'rec_text': text} for text in (rec_texts or [])]

    class PaddleOCR:
        def __init__(self, **kwargs):
            calls['pipe'].append(kwargs)
            if len(calls['pipe']) <= pipeline_type_errors:
                raise TypeError('unexpected keyword')

        def predict(self, array):
            raise TypeError('2.x API only')

        def ocr(self, array, cls=True):
            return [[[None, (text, 0.9)] for text in (pipeline or [])]]

    if rec_texts is not None:
        module.TextRecognition = TextRecognition
    module.PaddleOCR = PaddleOCR
    return module, calls


@unittest.skipUnless(HAS_IMAGE_LIBS, 'numpy·pillow 미설치(선택 설치)')
class LocalOcrTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {'CAPTCHA_DEBUG_DIR': tmp.name,
                                      'CAPTCHA_ANSWER_LENGTH': '6',
                                      'CAPTCHA_DIGITS_ONLY': '1'})
        env.start()
        self.addCleanup(env.stop)
        self.debug = Path(tmp.name) / 'captcha_debug_last.png'

    def test_paddle_rec_invalid_then_pipeline_valid(self):
        module, calls = fake_paddle(rec_texts=['12', '345'], pipeline=['678 901'])
        with patch.dict(sys.modules, {'paddleocr': module}):
            method = captcha.PaddleOCRMethod()
            self.assertTrue(method.is_available())
            # 인식 전용: 모델 지정 실패 뒤 기본 인자로 성공
            self.assertEqual(calls['rec'], [{'model_name': method._REC_MODEL}, {}])
            # 파이프라인: 첫 인자 조합 TypeError 뒤 두 번째 조합으로 성공
            self.assertEqual(len(calls['pipe']), 2)
            # rec '12345'(5자리)는 형식 불일치, 파이프라인 '678901'이 답
            self.assertEqual(method.solve(png_bytes()), '678901')
        self.assertTrue(self.debug.exists())                     # 디버그 캡처 저장

    def test_paddle_without_valid_answer(self):
        module, _ = fake_paddle(rec_texts=['12'], pipeline=[])
        with patch.dict(sys.modules, {'paddleocr': module}):
            method = captcha.PaddleOCRMethod()
            self.assertIsNone(method.solve(png_bytes()))
            self.assertIsNone(method.solve(b'broken image'))

    def test_paddle_pipeline_init_all_fail(self):
        module, calls = fake_paddle(pipeline_type_errors=99)   # 모든 조합 거부
        with patch.dict(sys.modules, {'paddleocr': module}):
            method = captcha.PaddleOCRMethod()
        self.assertEqual(len(calls['pipe']), 6)
        self.assertFalse(method.is_available())
        self.assertIsNone(method.solve(png_bytes()))

    def test_paddle_not_installed(self):
        with patch.dict(sys.modules, {'paddleocr': None}):
            self.assertFalse(captcha.PaddleOCRMethod().is_available())

    def test_ddddocr_engines_and_answer(self):
        module = ModuleType('ddddocr')
        made = []

        class DdddOcr:
            def __init__(self, show_ad=None, beta=False):
                if show_ad is not None:
                    raise TypeError('old version has no show_ad')
                made.append(beta)
                self.beta = beta

            def classification(self, png):
                if not self.beta:
                    raise RuntimeError('model error')
                return 'O1234S'

        module.DdddOcr = DdddOcr
        with patch.dict(sys.modules, {'ddddocr': module}):
            method = captcha.DdddOcrMethod()
            self.assertEqual(made, [False, True])          # show_ad 없는 생성자로 재시도
            self.assertEqual(method.solve(png_bytes()), '012345')
            self.assertIsNone(method.solve(b'broken image'))

    def test_ddddocr_only_wrong_format(self):
        module = ModuleType('ddddocr')
        module.DdddOcr = lambda **kw: SimpleNamespace(classification=lambda png: '12')
        with patch.dict(sys.modules, {'ddddocr': module}):
            self.assertIsNone(captcha.DdddOcrMethod().solve(png_bytes()))
        with patch.dict(sys.modules, {'ddddocr': None}):
            self.assertFalse(captcha.DdddOcrMethod().is_available())


class SolverConfigTests(unittest.TestCase):
    def solver(self, method):
        with patch.dict(os.environ, {'CAPTCHA_METHOD': method, 'TWOCAPTCHA_API_KEY': ''}), \
                patch.dict(sys.modules, {'paddleocr': None, 'ddddocr': None}):
            return captcha.CaptchaSolver()

    def test_method_env_selects_methods(self):
        names = {m: [x.name for x in self.solver(m).methods]
                 for m in ('auto', 'twocaptcha', 'paddleocr', 'ddddocr', 'none')}
        self.assertEqual(names['auto'], ['TwoCaptchaMethod', 'PaddleOCRMethod', 'DdddOcrMethod'])
        self.assertEqual(names['twocaptcha'], ['TwoCaptchaMethod'])
        self.assertEqual(names['paddleocr'], ['PaddleOCRMethod'])
        self.assertEqual(names['ddddocr'], ['DdddOcrMethod'])
        self.assertEqual(names['none'], [])
        self.assertEqual(self.solver('auto').get_available_methods(), [])

    def test_method_error_moves_to_next(self):
        solver = self.solver('none')
        broken = Mock(spec=['solve', 'is_available', 'name'])
        broken.name = 'Broken'
        broken.is_available.return_value = True
        broken.solve.side_effect = RuntimeError('crash')
        good = Mock(spec=['solve', 'is_available', 'name'])
        good.name = 'Good'
        good.is_available.return_value = True
        good.solve.return_value = '111222'
        unavailable = Mock(spec=['solve', 'is_available', 'name'])
        unavailable.name = 'Off'
        unavailable.is_available.return_value = False
        solver.methods = [unavailable, broken, good]
        self.assertEqual(solver.solve(b'img'), '111222')
        unavailable.solve.assert_not_called()

    def test_all_methods_fail(self):
        solver = self.solver('none')
        self.assertIsNone(solver.solve(b'img'))

    def test_shared_solver_is_created_once(self):
        with patch.object(captcha, '_shared_solver', None), \
                patch.object(captcha, 'CaptchaSolver') as cls:
            first = captcha.get_solver()
            second = captcha.get_solver()
        self.assertIs(first, second)
        cls.assert_called_once()

    def test_warm_up_swallows_init_error(self):
        with patch.object(captcha, '_shared_solver', None), \
                patch.object(captcha, 'CaptchaSolver', side_effect=RuntimeError('ocr')):
            captcha.warm_up_solver()                            # 예외를 올리지 않는다


if __name__ == '__main__':
    unittest.main()
