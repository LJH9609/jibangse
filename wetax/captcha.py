# -*- coding: utf-8 -*-
"""위택스 자동입력 방지문자(CAPTCHA) 자동 풀이 모듈.

"등기부등본 발급" 프로젝트(gov24/captcha.py)와 동일한 방식을 그대로 따른다:
이미지 자체를 풀어주는 방법을 우선순위대로 여러 개 준비해 두고, 앞의 방법이
쓸 수 없거나(설정 안 됨) 실패하면 다음 방법으로 자동 전환한다.

지원 방법(우선순위 순):
  1. 2CAPTCHA API   - 가장 안정적(유료)
  2. PaddleOCR      - 로컬 OCR(무료, 한글/숫자 지원)

브라우저(Playwright) 조작(이미지 캡처·입력칸 채우기 등)은 wetax_captcha.py 가
담당하고, 이 모듈은 "이미지 bytes -> 문자열" 풀이만 책임진다.

env vars:
  CAPTCHA_METHOD: 'twocaptcha' | 'paddleocr' | 'auto' (default: 'auto')
  TWOCAPTCHA_API_KEY: 2CAPTCHA API 키
  CAPTCHA_TIMEOUT: 2CAPTCHA 풀이 제한시간(초, default: 20)
  CAPTCHA_RETRY: 2CAPTCHA 업로드 재시도 횟수(default: 3)
"""
import base64
import logging
import os
import time
from io import BytesIO
from typing import Optional

logger = logging.getLogger(__name__)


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
    """2CAPTCHA API 기반 풀이."""

    def __init__(self, api_key: Optional[str] = None, timeout: int = 20, retry: int = 3):
        super().__init__(timeout, retry)
        self.api_key = api_key or os.getenv("TWOCAPTCHA_API_KEY", "")
        self.base_url = "http://2captcha.com"
        try:
            import requests
            self.requests = requests
        except ImportError:
            self.requests = None

    def is_available(self) -> bool:
        return bool(self.api_key and self.requests)

    def solve(self, image_data: bytes) -> Optional[str]:
        if not self.is_available():
            logger.warning("2CAPTCHA: API 키가 없습니다")
            return None

        for attempt in range(self.retry):
            try:
                upload_response = self.requests.post(
                    f"{self.base_url}/api/upload",
                    data={
                        "apikey": self.api_key,
                        "method": "base64",
                        "base64": base64.b64encode(image_data).decode(),
                        "json": 1,
                    },
                    timeout=10,
                )
                upload_response.raise_for_status()
                result = upload_response.json()

                if result.get("status") != 0:
                    logger.error(f"2CAPTCHA 업로드 실패: {result}")
                    continue

                captcha_id = result["captcha"]
                logger.debug(f"2CAPTCHA 업로드 성공: {captcha_id}")

                deadline = time.time() + self.timeout
                while time.time() < deadline:
                    time.sleep(3)  # 2CAPTCHA 권장: 3초 후 폴링

                    poll_response = self.requests.get(
                        f"{self.base_url}/api/res",
                        params={
                            "apikey": self.api_key,
                            "action": "get",
                            "captcha": captcha_id,
                            "json": 1,
                        },
                        timeout=10,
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

                    answer = poll_result.get("request", "").strip()
                    if answer:
                        logger.info(f"2CAPTCHA 풀이 성공: {answer}")
                        return answer

                logger.warning(f"2CAPTCHA 풀이 타임아웃 (시도 {attempt + 1}/{self.retry})")

            except Exception as e:
                logger.error(f"2CAPTCHA 오류: {e}")

        return None


class PaddleOCRMethod(CaptchaMethod):
    """PaddleOCR 기반 로컬 풀이(무료, 한글/숫자 지원)."""

    def __init__(self, timeout: int = 20, retry: int = 3):
        super().__init__(timeout, retry)
        self.ocr = None
        try:
            from paddleocr import PaddleOCR
            # oneDNN(MKL-DNN) 가속이 일부 환경의 PaddlePaddle 빌드와 충돌하므로 비활성화한다.
            # CAPTCHA처럼 작은 이미지는 순수 CPU 연산으로도 충분히 빠르다.
            init_attempts = [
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
                except TypeError as e:
                    last_error = e
                    continue
            if self.ocr is None and last_error:
                raise last_error
            logger.info("PaddleOCR 초기화 성공 (oneDNN 비활성화)")
        except ImportError:
            logger.debug("PaddleOCR 미설치")
        except Exception as e:
            logger.error(f"PaddleOCR 초기화 오류: {e}")

    def is_available(self) -> bool:
        return self.ocr is not None

    def solve(self, image_data: bytes) -> Optional[str]:
        if not self.is_available():
            return None

        try:
            from PIL import Image
            import numpy as np

            img = Image.open(BytesIO(image_data)).convert("RGB")

            # 이미지가 CAPTCHA치고 너무 작으면(잘못된 요소를 캡처) 업스케일해서 인식률을 높인다
            if img.size[0] < 150 or img.size[1] < 40:
                scale = max(150 / img.size[0], 40 / img.size[1], 1)
                new_size = (int(img.size[0] * scale), int(img.size[1] * scale))
                img = img.resize(new_size, Image.LANCZOS)
                logger.debug(f"CAPTCHA 이미지 업스케일: {img.size}")

            img_array = np.array(img)

            # PaddleOCR 3.x: predict(), 2.x: ocr(cls=True) - 둘 다 지원
            texts = []
            try:
                result = self.ocr.predict(img_array)
                for res in result:
                    rec_texts = res.get("rec_texts") if hasattr(res, "get") else getattr(res, "rec_texts", None)
                    if rec_texts:
                        texts.extend(t.strip() for t in rec_texts if t and t.strip())
            except (TypeError, AttributeError):
                result = self.ocr.ocr(img_array, cls=True)
                for line in result:
                    if line:
                        for item in line:
                            text = item[1][0].strip()
                            if text:
                                texts.append(text)

            answer = "".join(texts).upper()
            # CAPTCHA는 보통 공백 없는 영숫자
            answer = "".join(c for c in answer if c.isalnum())

            if answer:
                logger.info(f"PaddleOCR 풀이: {answer}")
                return answer
            logger.warning("PaddleOCR: 텍스트 없음")

        except Exception as e:
            logger.error(f"PaddleOCR 오류: {e}")

        return None


class CaptchaSolver:
    """통합 CAPTCHA 풀이 관리자.

    우선순위: 2CAPTCHA(설정된 경우) -> PaddleOCR(설치된 경우).
    둘 다 쓸 수 없으면 get_available_methods()가 빈 목록을 반환하고,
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

        if not any(m.is_available() for m in self.methods):
            logger.warning("사용 가능한 CAPTCHA 자동 풀이 방법이 없습니다")

    def solve(self, image_data: bytes) -> Optional[str]:
        for method in self.methods:
            if not method.is_available():
                logger.debug(f"{method.name} 미사용")
                continue
            logger.info(f"{method.name} 시도 중...")
            try:
                answer = method.solve(image_data)
                if answer:
                    logger.info(f"{method.name} 성공: {answer}")
                    return answer
            except Exception as e:
                logger.error(f"{method.name} 오류: {e}")

        logger.error("모든 CAPTCHA 방법 실패")
        return None

    def get_available_methods(self) -> list:
        return [m.name for m in self.methods if m.is_available()]
