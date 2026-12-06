# -*- coding: utf-8 -*-
"""위택스 자동입력 방지문자(CAPTCHA) 자동 풀이 모듈.

"등기부등본 발급" 프로젝트(gov24/captcha.py)와 같은 구조를 따른다:
이미지 자체를 풀어주는 방법을 우선순위대로 여러 개 준비해 두고, 앞의 방법이
쓸 수 없거나(설정 안 됨) 실패하면 다음 방법으로 자동 전환한다.

지원 방법(우선순위 순):
  1. 2CAPTCHA API   - 가장 안정적(유료, TWOCAPTCHA_API_KEY 필요)
  2. PaddleOCR      - 로컬 OCR(무료). 인식 전용(TextRecognition) 모듈을 우선 쓴다
  3. ddddocr        - 로컬 경량 CAPTCHA 전용 OCR(무료). PaddleOCR 보조

위택스 CAPTCHA(/etq/captcha/image.do)의 실측 특징:
  - 200x60 PNG, **투명 배경(RGBA)** 위에 굵은 검정 숫자 6자리 + 빨강/파랑 취소선
  - 정답은 숫자 6자리 (etq-common.js: `6 != answer.length` 이면 오류)
  - 투명 배경을 그대로 RGB로 바꾸면 "검정 글자 + 검정 배경"이 되어 어떤 OCR도
    글자를 못 읽는다. 반드시 흰 배경 위에 합성(prepare_image)한 뒤 풀어야 한다.

브라우저(Playwright) 조작(이미지 캡처·입력칸 채우기 등)은 captcha_browser.py 가
담당하고, 이 모듈은 "이미지 bytes -> 문자열" 풀이만 책임진다.

env vars:
  CAPTCHA_METHOD: 'twocaptcha' | 'paddleocr' | 'ddddocr' | 'auto' (default: 'auto')
  TWOCAPTCHA_API_KEY: 2CAPTCHA API 키
  CAPTCHA_TIMEOUT: 2CAPTCHA 풀이 제한시간(초, default: 20)
  CAPTCHA_RETRY: 2CAPTCHA 업로드 재시도 횟수(default: 3)
  CAPTCHA_ANSWER_LENGTH: 정답 자릿수(default: 6, 0이면 4~8자리 허용)
  CAPTCHA_DIGITS_ONLY: '1'이면 숫자만 정답으로 인정(default: '1')
  CAPTCHA_DEBUG_DIR: 마지막 캡처 이미지를 저장할 폴더(default: <현재 폴더>/logs)
"""
import base64
import inspect
import logging
import os
import threading
import time
from io import BytesIO
from typing import List, Optional

from wetax.credentials import (
    mask_text,
    resolve_twocaptcha_api_key,
    wrap_secret,
)

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------------
# 정답 형식
# ----------------------------------------------------------------------------
def _answer_length() -> int:
    try:
        return int(os.getenv("CAPTCHA_ANSWER_LENGTH", "6"))
    except ValueError:
        return 6


def _digits_only() -> bool:
    return os.getenv("CAPTCHA_DIGITS_ONLY", "1") != "0"


# OCR이 숫자를 비슷한 글자로 잘못 읽었을 때의 보정표 (숫자 전용 모드에서만 사용)
_CONFUSION = {
    "O": "0", "o": "0", "D": "0", "Q": "0", "U": "0",
    "I": "1", "i": "1", "l": "1", "L": "1", "|": "1", "!": "1",
    "Z": "2", "z": "2",
    "E": "3",
    "A": "4", "h": "4",
    "S": "5", "s": "5",
    "G": "6", "b": "6",
    "T": "7",
    "B": "8",
    "g": "9", "q": "9",
}


def normalize_answer(text: Optional[str]) -> str:
    """OCR 결과를 CAPTCHA 정답 후보 문자열로 정리한다(공백/기호 제거, 숫자 보정)."""
    if not text:
        return ""
    text = str(text).strip()
    if _digits_only():
        mapped = "".join(_CONFUSION.get(c, c) for c in text)
        return "".join(c for c in mapped if c.isdigit())
    return "".join(c for c in text.upper() if c.isalnum())


def is_valid_answer(answer: Optional[str]) -> bool:
    """정답 후보가 위택스가 받아 줄 형식(기본: 숫자 6자리)인지 검사한다."""
    if not answer:
        return False
    if _digits_only():
        if not answer.isdigit():
            return False
    elif not answer.isalnum():
        return False
    length = _answer_length()
    if length > 0:
        return len(answer) == length
    return 4 <= len(answer) <= 8


class _StopSignal(BaseException):
    """풀이 중 중지 요청. 풀이 수단의 `except Exception`에 먹히지 않도록 BaseException이다."""

    def __init__(self, original: BaseException):
        super().__init__(original)
        self.original = original


def _guard_stop(check_stop):
    """check_stop이 던진 예외를 _StopSignal로 감싸 풀이기 밖까지 올려 보낸다."""
    def guarded():
        if check_stop is None:
            return
        try:
            check_stop()
        except Exception as e:
            raise _StopSignal(e)
    return guarded


def _sleep(seconds: float, check_stop) -> None:
    """중지 요청에 0.25초 안에 반응하며 기다린다."""
    deadline = time.time() + seconds
    while True:
        check_stop()
        left = deadline - time.time()
        if left <= 0:
            return
        time.sleep(min(0.25, left))


# ----------------------------------------------------------------------------
# 이미지 전처리
# ----------------------------------------------------------------------------
def prepare_image(image_data: bytes):
    """PNG/JPG bytes -> 흰 배경 위에 합성한 PIL RGB 이미지.

    위택스 CAPTCHA는 투명 배경이라 `convert('RGB')`만 하면 배경이 검정이 된다.
    """
    from PIL import Image

    img = Image.open(BytesIO(image_data))
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        img = img.convert("RGBA")
        background = Image.new("RGBA", img.size, (255, 255, 255, 255))
        img = Image.alpha_composite(background, img)
    return img.convert("RGB")


def strip_color_lines(img, threshold: int = 110):
    """빨강/파랑 취소선 등 유채색 픽셀을 지우고 검정 글자만 남긴다."""
    import numpy as np
    from PIL import Image

    arr = np.asarray(img.convert("RGB")).astype(int)
    dark = (arr[..., 0] < threshold) & (arr[..., 1] < threshold) & (arr[..., 2] < threshold)
    out = np.full(arr.shape, 255, dtype=np.uint8)
    out[dark] = 0
    return Image.fromarray(out)


def upscale(img, factor: int = 3, pad: int = 15):
    """작은 CAPTCHA를 확대하고 흰 여백을 둘러 OCR이 글자를 놓치지 않게 한다."""
    from PIL import Image

    w, h = img.size
    big = img.resize((w * factor, h * factor), Image.LANCZOS)
    canvas = Image.new("RGB", (w * factor + 2 * pad, h * factor + 2 * pad), "white")
    canvas.paste(big, (pad, pad))
    return canvas


def _to_png_bytes(img) -> bytes:
    buf = BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def save_debug_image(img, name: str = "captcha_debug_last.png") -> Optional[str]:
    """풀이에 쓴 이미지를 파일로 남겨 인식 실패 원인을 눈으로 확인할 수 있게 한다."""
    try:
        debug_dir = os.getenv("CAPTCHA_DEBUG_DIR") or os.path.join(os.getcwd(), "logs")
        os.makedirs(debug_dir, exist_ok=True)
        path = os.path.join(debug_dir, name)
        img.save(path)
        return path
    except Exception:
        return None


def _image_variants(img) -> List[tuple]:
    """(이름, 이미지) 순서대로 시도할 전처리 변형들. 실측상 원본(흰 배경)이 가장 잘 읽힌다."""
    variants = [("flat", img)]
    try:
        variants.append(("clean", strip_color_lines(img)))
    except Exception:
        pass
    try:
        variants.append(("up3", upscale(img)))
    except Exception:
        pass
    return variants


# ----------------------------------------------------------------------------
# 풀이 방법들
# ----------------------------------------------------------------------------
class CaptchaMethod:
    """CAPTCHA 풀이 방법의 공통 기반 클래스."""

    def __init__(self, timeout: int = 20, retry: int = 3):
        self.timeout = timeout
        self.retry = retry
        self.name = self.__class__.__name__

    def solve(self, image_data: bytes) -> Optional[str]:
        """이미지에서 CAPTCHA 텍스트 추출. 실패 시 None 반환."""
        raise NotImplementedError

    def is_available(self) -> bool:
        """이 방법이 사용 가능한지(설정/설치 여부) 확인."""
        raise NotImplementedError


class TwoCaptchaMethod(CaptchaMethod):
    """2CAPTCHA API 기반 풀이.

    API 키는 공통 로그인 금고(``twocaptcha``)에서 먼저 읽고,
    없을 때만 환경변수 ``TWOCAPTCHA_API_KEY``를 예비로 사용한다.
    """

    def __init__(self, api_key: Optional[str] = None, timeout: int = 20, retry: int = 3, *, vault=None):
        super().__init__(timeout, retry)
        if api_key is not None:
            self._api_key_secret = wrap_secret(api_key) if api_key else None
        else:
            self._api_key_secret = resolve_twocaptcha_api_key(vault=vault)
        self.base_url = "https://2captcha.com"
        try:
            import requests
            self.requests = requests
        except ImportError:
            self.requests = None

    @property
    def api_key(self):
        """비밀 원문을 노출하지 않는 불투명 Secret 핸들(미설정이면 None)."""
        return self._api_key_secret

    def is_available(self) -> bool:
        return bool(self._api_key_secret and self.requests)

    def solve(self, image_data: bytes, check_stop=None) -> Optional[str]:
        check_stop = check_stop or (lambda: None)
        if not self.is_available():
            logger.warning("2CAPTCHA: API 키가 없습니다")
            return None

        # 투명 배경을 흰색으로 합성해서 보낸다(사람이 봐도 검정 배경이면 못 읽는다)
        try:
            image_data = _to_png_bytes(prepare_image(image_data))
        except Exception:
            pass

        extra = {}
        if _digits_only():
            extra["numeric"] = 1
        length = _answer_length()
        if length > 0:
            extra["min_len"] = length
            extra["max_len"] = length

        encoded_image = base64.b64encode(image_data).decode()
        key_secret = self._api_key_secret
        assert key_secret is not None

        for attempt in range(self.retry):
            check_stop()
            try:
                upload_response = key_secret.use(
                    lambda raw_key: self.requests.post(
                        f"{self.base_url}/api/upload",
                        data={
                            "apikey": raw_key,
                            "method": "base64",
                            "base64": encoded_image,
                            "json": 1,
                            **extra,
                        },
                        timeout=10,
                    )
                )
                upload_response.raise_for_status()
                result = upload_response.json()

                if result.get("status") != 0:
                    logger.error(f"2CAPTCHA 업로드 실패: {mask_text(result)}")
                    continue

                captcha_id = result["captcha"]
                logger.debug(f"2CAPTCHA 업로드 성공: {captcha_id}")

                deadline = time.time() + self.timeout
                while time.time() < deadline:
                    _sleep(3, check_stop)  # 2CAPTCHA 권장: 3초 후 폴링

                    poll_response = key_secret.use(
                        lambda raw_key: self.requests.get(
                            f"{self.base_url}/api/res",
                            params={
                                "apikey": raw_key,
                                "action": "get",
                                "captcha": captcha_id,
                                "json": 1,
                            },
                            timeout=10,
                        )
                    )
                    poll_response.raise_for_status()
                    poll_result = poll_response.json()

                    if poll_result.get("status") == 0:
                        if poll_result.get("is_captcha") == 1:
                            continue  # 아직 풀이 중
                        logger.warning("2CAPTCHA: CAPTCHA 인식 실패")
                        break

                    if poll_result.get("status") == 255:
                        logger.warning("2CAPTCHA: CAPTCHA 품질 오류")
                        break

                    answer = normalize_answer(poll_result.get("request", ""))
                    if answer:
                        logger.info(f"2CAPTCHA 풀이 성공: {answer}")
                        return answer

                logger.warning(f"2CAPTCHA 풀이 타임아웃 (시도 {attempt + 1}/{self.retry})")

            except Exception as e:
                logger.error(f"2CAPTCHA 오류: {mask_text(e)}")

        return None


class PaddleOCRMethod(CaptchaMethod):
    """PaddleOCR 기반 로컬 풀이(무료).

    위택스 CAPTCHA는 글자 검출(detection) 단계에서 상자를 못 찾는 경우가 많아
    (200x60의 작은 한 줄 이미지) 인식 전용 모듈(TextRecognition)로 이미지 전체를
    한 줄로 바로 읽는 방식을 우선 쓰고, 그것이 없으면 전체 파이프라인을 쓴다.
    """

    _REC_MODEL = "PP-OCRv6_medium_rec"

    def __init__(self, timeout: int = 20, retry: int = 3):
        super().__init__(timeout, retry)
        self.ocr = None
        self.rec = None
        try:
            import paddleocr
        except ImportError:
            logger.debug("PaddleOCR 미설치")
            return

        # 1) 인식 전용 모듈 (PaddleOCR 3.x)
        text_recognition = getattr(paddleocr, "TextRecognition", None)
        if text_recognition is not None:
            for kwargs in (dict(model_name=self._REC_MODEL), dict()):
                try:
                    self.rec = text_recognition(**kwargs)
                    logger.info(f"PaddleOCR TextRecognition 초기화 성공 {kwargs or ''}")
                    break
                except Exception as e:
                    logger.debug(f"PaddleOCR TextRecognition 초기화 실패 {kwargs}: {e}")

        # 2) 전체 파이프라인(검출+인식) - 인식 전용이 실패했을 때의 보조
        try:
            from paddleocr import PaddleOCR
            # oneDNN(MKL-DNN) 가속이 일부 환경의 PaddlePaddle 빌드와 충돌하므로 비활성화한다.
            init_attempts = [
                dict(use_textline_orientation=False, use_doc_orientation_classify=False,
                     use_doc_unwarping=False, lang="en", enable_mkldnn=False),
                dict(use_textline_orientation=True, lang="en", enable_mkldnn=False),
                dict(use_angle_cls=True, lang="en", enable_mkldnn=False),
                dict(lang="en", enable_mkldnn=False),
                dict(lang="en"),
                dict(),
            ]
            last_error = None
            for kwargs in init_attempts:
                try:
                    self.ocr = PaddleOCR(**kwargs)
                    break
                except (TypeError, ValueError) as e:
                    last_error = e
                    continue
            if self.ocr is None and last_error:
                raise last_error
            logger.info("PaddleOCR 파이프라인 초기화 성공 (oneDNN 비활성화)")
        except Exception as e:
            logger.error(f"PaddleOCR 파이프라인 초기화 오류: {e}")

    def is_available(self) -> bool:
        return self.rec is not None or self.ocr is not None

    # -- 내부 --
    def _rec_texts(self, img) -> List[str]:
        """인식 전용 모듈로 이미지 전체를 한 줄로 읽는다."""
        import numpy as np

        texts = []
        for res in self.rec.predict(np.asarray(img)):
            data = res if hasattr(res, "get") else getattr(res, "__dict__", {})
            text = data.get("rec_text")
            if text and str(text).strip():
                texts.append(str(text).strip())
        return texts

    def _pipeline_texts(self, img) -> List[str]:
        """검출+인식 파이프라인. PaddleOCR 3.x: predict(), 2.x: ocr(cls=True) 둘 다 지원."""
        import numpy as np

        img_array = np.asarray(img)
        texts = []
        try:
            result = self.ocr.predict(img_array)
            for res in result:
                rec_texts = res.get("rec_texts") if hasattr(res, "get") else getattr(res, "rec_texts", None)
                if rec_texts:
                    texts.extend(t.strip() for t in rec_texts if t and t.strip())
        except (TypeError, AttributeError):
            result = self.ocr.ocr(img_array, cls=True)
            for line in result or []:
                if line:
                    for item in line:
                        text = item[1][0].strip()
                        if text:
                            texts.append(text)
        return texts

    def solve(self, image_data: bytes) -> Optional[str]:
        if not self.is_available():
            return None

        try:
            img = prepare_image(image_data)
        except Exception as e:
            logger.error(f"PaddleOCR: 이미지 해석 실패: {e}")
            return None

        path = save_debug_image(img)
        if path:
            logger.info(f"CAPTCHA 캡처 이미지 저장: {path} (크기: {img.size})")

        candidates = []
        for variant_name, variant in _image_variants(img):
            readers = []
            if self.rec is not None:
                readers.append(("rec", self._rec_texts))
            if self.ocr is not None:
                readers.append(("pipeline", self._pipeline_texts))
            for reader_name, reader in readers:
                try:
                    texts = reader(variant)
                except Exception as e:
                    logger.debug(f"PaddleOCR {reader_name}/{variant_name} 오류: {e}")
                    continue
                raw = "".join(texts)
                answer = normalize_answer(raw)
                logger.debug(f"PaddleOCR {reader_name}/{variant_name}: {raw!r} -> {answer!r}")
                if is_valid_answer(answer):
                    logger.info(f"PaddleOCR 풀이({reader_name}/{variant_name}): {answer}")
                    return answer
                if answer:
                    candidates.append(answer)

        if candidates:
            logger.warning(f"PaddleOCR: 형식에 맞는 답 없음 (후보: {candidates})")
        else:
            logger.warning("PaddleOCR: 텍스트 없음")
        return None


class DdddOcrMethod(CaptchaMethod):
    """ddddocr 기반 로컬 풀이(무료, CAPTCHA 전용 경량 모델). PaddleOCR과 서로 보완한다."""

    def __init__(self, timeout: int = 20, retry: int = 3):
        super().__init__(timeout, retry)
        self.engines = []
        try:
            import ddddocr
        except ImportError:
            logger.debug("ddddocr 미설치")
            return
        for kwargs in (dict(), dict(beta=True)):
            try:
                self.engines.append(ddddocr.DdddOcr(show_ad=False, **kwargs))
            except TypeError:
                try:
                    self.engines.append(ddddocr.DdddOcr(**kwargs))
                except Exception as e:
                    logger.debug(f"ddddocr 초기화 실패 {kwargs}: {e}")
            except Exception as e:
                logger.debug(f"ddddocr 초기화 실패 {kwargs}: {e}")
        if self.engines:
            logger.info(f"ddddocr 초기화 성공 (모델 {len(self.engines)}개)")

    def is_available(self) -> bool:
        return bool(self.engines)

    def solve(self, image_data: bytes) -> Optional[str]:
        if not self.is_available():
            return None
        try:
            img = prepare_image(image_data)
        except Exception as e:
            logger.error(f"ddddocr: 이미지 해석 실패: {e}")
            return None

        save_debug_image(img)

        candidates = []
        for variant_name, variant in _image_variants(img):
            png = _to_png_bytes(variant)
            for idx, engine in enumerate(self.engines):
                try:
                    raw = engine.classification(png)
                except Exception as e:
                    logger.debug(f"ddddocr[{idx}]/{variant_name} 오류: {e}")
                    continue
                answer = normalize_answer(raw)
                logger.debug(f"ddddocr[{idx}]/{variant_name}: {raw!r} -> {answer!r}")
                if is_valid_answer(answer):
                    logger.info(f"ddddocr 풀이([{idx}]/{variant_name}): {answer}")
                    return answer
                if answer:
                    candidates.append(answer)

        if candidates:
            logger.warning(f"ddddocr: 형식에 맞는 답 없음 (후보: {candidates})")
        else:
            logger.warning("ddddocr: 텍스트 없음")
        return None


# ----------------------------------------------------------------------------
# 통합 관리자
# ----------------------------------------------------------------------------
class CaptchaSolver:
    """통합 CAPTCHA 풀이 관리자.

    우선순위: 2CAPTCHA(설정된 경우) -> PaddleOCR(설치된 경우) -> ddddocr(설치된 경우).
    아무 것도 쓸 수 없으면 get_available_methods()가 빈 목록을 반환하고,
    호출자는 사용자 수동 입력으로 넘어가야 한다.
    """

    def __init__(self):
        self.timeout = int(os.getenv("CAPTCHA_TIMEOUT", "20"))
        self.retry = int(os.getenv("CAPTCHA_RETRY", "3"))
        method = os.getenv("CAPTCHA_METHOD", "auto").lower()

        self.methods = []
        if method in ("twocaptcha", "auto"):
            self.methods.append(TwoCaptchaMethod(timeout=self.timeout, retry=self.retry))
        if method in ("paddleocr", "auto"):
            self.methods.append(PaddleOCRMethod(timeout=self.timeout, retry=self.retry))
        if method in ("ddddocr", "auto"):
            self.methods.append(DdddOcrMethod(timeout=self.timeout, retry=self.retry))

        if not any(m.is_available() for m in self.methods):
            logger.warning("사용 가능한 CAPTCHA 자동 풀이 방법이 없습니다")

    def solve(self, image_data: bytes, check_stop=None) -> Optional[str]:
        """첫 번째로 형식에 맞는 답을 낸 방법의 결과를 돌려준다. 모두 실패하면 None.

        check_stop이 예외를 던지면(중지 요청) 풀이를 멈추고 그 예외를 그대로 올린다."""
        guarded = _guard_stop(check_stop)
        try:
            return self._solve(image_data, guarded)
        except _StopSignal as stop:
            raise stop.original

    def _solve(self, image_data: bytes, check_stop) -> Optional[str]:
        for method in self.methods:
            check_stop()
            if not method.is_available():
                logger.debug(f"{method.name} 미사용")
                continue
            logger.info(f"{method.name} 시도 중...")
            kwargs = {}
            if "check_stop" in inspect.signature(method.solve).parameters:
                kwargs["check_stop"] = check_stop
            try:
                answer = method.solve(image_data, **kwargs)
                if is_valid_answer(answer):
                    logger.info(f"{method.name} 성공: {answer}")
                    return answer
                if answer:
                    logger.info(f"{method.name} 결과 '{answer}'는 정답 형식이 아니라 다음 방법으로 넘어갑니다")
            except Exception as e:
                logger.error(f"{method.name} 오류: {e}")

        logger.error("모든 CAPTCHA 방법 실패")
        return None

    def get_available_methods(self) -> list:
        return [m.name for m in self.methods if m.is_available()]


_solver_lock = threading.Lock()
_shared_solver: Optional[CaptchaSolver] = None


def get_solver() -> CaptchaSolver:
    """프로그램 전체가 공유하는 solver. OCR 초기화가 느리므로 한 번만 만든다."""
    global _shared_solver
    with _solver_lock:
        if _shared_solver is None:
            _shared_solver = CaptchaSolver()
        return _shared_solver


def warm_up_solver() -> None:
    """백그라운드에서 미리 OCR을 초기화해 두고 싶을 때 호출한다(스레드에서 실행해도 안전)."""
    try:
        get_solver()
    except Exception as e:
        logger.error(f"CAPTCHA solver 초기화 오류: {e}")


def python_version_hint() -> str:
    """OCR을 못 쓰는 흔한 원인(Python 3.13+)을 사용자에게 알려 줄 문구."""
    import sys

    if sys.version_info >= (3, 13):
        return (f"현재 Python {sys.version_info.major}.{sys.version_info.minor}에서는 paddleocr/ddddocr가 "
                "설치되지 않습니다. `py -3.12 지방세_v<버전>.py`로 실행하세요.")
    return "py -3.12 -m pip install paddleocr paddlepaddle pillow numpy ddddocr 로 설치하세요."


__all__ = [
    "CaptchaSolver", "CaptchaMethod", "TwoCaptchaMethod", "PaddleOCRMethod", "DdddOcrMethod",
    "get_solver", "warm_up_solver", "python_version_hint",
    "normalize_answer", "is_valid_answer", "prepare_image", "strip_color_lines", "upscale",
    "save_debug_image",
]
