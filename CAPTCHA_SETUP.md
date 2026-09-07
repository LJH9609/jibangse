# 위택스 자동입력 방지문자(CAPTCHA) 자동 풀이 설정

"등기부등본 발급" 프로젝트(gov24/captcha.py)와 동일한 방식입니다:
CAPTCHA 이미지를 자동으로 풀어주는 방법을 우선순위대로 시도하고, 모두
실패하면(또는 아무 것도 설정하지 않았으면) 기존처럼 브라우저에서 직접
입력하도록 안내합니다 — 자동화 실패가 곧 진행 불가로 이어지지 않습니다.

## 지원 방법

| 방법 | 설명 | 비용 | 정확도 |
|------|------|------|--------|
| **2CAPTCHA** | 온라인 API 서비스 | 유료(1000건 약 $1) | 매우 높음 |
| **PaddleOCR** | 로컬 OCR 엔진 | 무료 | 중간 |
| (미설정) | 브라우저에서 직접 입력 | 무료 | - |

## ⚠️ PaddleOCR을 쓰려면 Python 3.12로 실행해야 함

이 프로젝트는 `python`(Python 3.14)으로 실행해 왔지만, `paddlepaddle`은
아직 Python 3.14용 배포판이 없습니다(2026-09 기준 `pip install paddlepaddle`이
3.14에서 실패). PaddleOCR 자동 풀이를 쓰려면 이 컴퓨터에 함께 설치된
**Python 3.12**(`py -3.12`)로 실행해야 합니다. 2CAPTCHA만 쓸 경우
(`requests`만 필요) 이 문제가 없어 3.14에서도 그대로 동작합니다.

## 설치

### 2CAPTCHA (권장, 어떤 Python 버전에서도 동작)

```powershell
pip install requests
[Environment]::SetEnvironmentVariable("TWOCAPTCHA_API_KEY", "YOUR_API_KEY", "User")
```

https://2captcha.com 에서 회원가입 후 Settings > API Key 에서 키를 확인합니다.

### PaddleOCR (로컬, 무료 — Python 3.12 필요)

```powershell
py -3.12 -m pip install playwright pywin32 pywinauto paddleocr paddlepaddle pillow
py -3.12 -m playwright install chromium
```

첫 실행 시 모델을 내려받느라 1~2분 걸릴 수 있습니다. 이후 실행부터는
캐시된 모델을 써서 몇 초 안에 초기화됩니다.

## 사용

기본값은 `auto`로, 2CAPTCHA가 설정돼 있으면 우선 사용하고 없으면
PaddleOCR로 넘어가며, 둘 다 없으면 기존처럼 사용자가 브라우저에서 직접
입력하도록 안내합니다. 아무 것도 설치/설정하지 않아도 프로그램은 그대로
동작합니다(자동 풀이만 건너뜁니다).

```powershell
# 방법을 강제로 고정하고 싶을 때
$env:CAPTCHA_METHOD = "twocaptcha"   # 또는 "paddleocr"

# 풀이 제한시간 / 재시도 횟수 조정 (기본 20초, 3회)
$env:CAPTCHA_TIMEOUT = "30"
$env:CAPTCHA_RETRY = "5"

py -3.12 지방세.py
```

## 동작 방식

`wetax/captcha_browser.py`가 화면에서 CAPTCHA 이미지를 찾아
`wetax/captcha.py`(2CAPTCHA/PaddleOCR)로 풀이하고, 입력칸에 사람처럼
한 글자씩 채운 뒤 [확인]을 누릅니다. 실패하면 '새로고침'을 눌러 새
CAPTCHA를 받아 재시도합니다(최대 15회). 그래도 실패하면 기존 방식대로
"브라우저에서 직접 입력해 주세요" 안내로 넘어갑니다.

위택스의 실제 CAPTCHA 마크업(고정 id 등)은 아직 확인되지 않았으므로,
고정 선택자로 못 찾을 경우 '새로고침' 글자 주변 요소를 크기로 추정하는
휴리스틱을 씁니다(gov24와 동일한 전략). 실제 화면에서 자동 인식이 잘 안
되면 선택자 목록(`wetax/captcha_browser.py`의 `_IMAGE_SELECTORS`)을
실측값으로 보완해야 할 수 있습니다.
