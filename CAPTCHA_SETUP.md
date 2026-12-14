# 위택스 자동입력 방지문자(CAPTCHA) 자동 풀이 설정

정부24 자동 발급 프로그램(`캡챠_자동입력_샘플/captcha.py`)과 같은 방식입니다:
CAPTCHA 이미지를 자동으로 풀어주는 방법을 우선순위대로 시도하고, 모두
실패하면(또는 아무 것도 설정하지 않았으면) 기존처럼 브라우저에서 직접
입력하도록 안내합니다 — 자동화 실패가 곧 진행 불가로 이어지지 않습니다.

## 위택스 CAPTCHA 실측 정보

| 항목 | 값 |
|---|---|
| 이미지 | `img#captchaImage`, `/etq/captcha/image.do`, 200×60 PNG, **투명 배경** |
| 입력칸 | `input#captchaAnswer` |
| 새로고침 | `button#btnCaptchaRefresh` (src를 `image.do?<uxid>`로 바꾸고 입력칸을 비움) |
| 정답 | **숫자 6자리** (굵은 검정 숫자 + 빨강/파랑 취소선) |
| 오답 시 | 브라우저 alert `자동입력방지문자(이)가 올바르지 않습니다` 또는 레이어 `#divAlertPop` |

주의: 이미지 주소를 다시 요청하면 서버가 **새 CAPTCHA를 발급**하므로 화면과
어긋납니다. 프로그램은 화면에 그려진 요소를 스크린샷해서 풉니다.

투명 배경 PNG를 그대로 RGB로 바꾸면 "검정 글자 + 검정 배경"이 되어 어떤
OCR도 읽지 못합니다(이전 버전이 매번 실패한 원인). 지금은 흰 배경 위에
합성한 뒤 풀이합니다.

## 지원 방법

| 방법 | 설명 | 비용 | 실측 정확도(위택스 8장) |
|------|------|------|------|
| **2CAPTCHA** | 온라인 API 서비스(사람이 풀어줌) | 유료(1000건 약 $1) | 매우 높음 |
| **PaddleOCR** | 로컬 OCR(인식 전용 모듈 사용) | 무료 | 6/8 |
| **ddddocr** | 로컬 경량 CAPTCHA OCR | 무료 | 6/8 (PaddleOCR과 보완, 합쳐서 7/8) |
| (미설정) | 브라우저에서 직접 입력 | 무료 | - |

기본값 `auto`는 2CAPTCHA(키가 있을 때) → PaddleOCR → ddddocr 순으로 시도하고,
**숫자 6자리** 형식에 맞는 첫 답을 입력합니다. 틀리면 '새로고침' 후 재시도
(최대 15회)하고, 그래도 안 되면 수동 입력 안내로 넘어갑니다.

## Python 3.12 자동 재실행

`paddlepaddle`은 Python 3.14용 배포판이 없어 로컬 OCR은 3.12에서만 동작합니다.
그래서 프로그램은 시작할 때 자기 버전을 확인하고, 3.12가 아니면 저장소 폴더의
`.venv`(uv로 만든 3.12 가상환경) 또는 직접 설치한 3.12(`py -3.12`·표준 설치 경로)를
찾아 **같은 인자로 자동으로 다시 실행**합니다(`wetax/python_launcher.py`).
`지방세 실행.cmd` 더블클릭, `py 지방세_v<버전>.py` 어느 쪽으로 띄워도 됩니다.

- 3.12가 어디에도 없으면 uv로 `.venv`를 만들고 `requirements.txt`를 설치한 뒤 다시 뜹니다
  (처음 한 번 몇 분). uv도 없으면 `py -m pip install uv` 안내를 남기고 멈춥니다.
- 재실행을 막고 현재 버전으로 억지로 돌리려면 `WETAX_NO_REEXEC=1`을 설정합니다(자동 풀이만 꺼짐).
- 2CAPTCHA만 쓸 경우(`requests`만 필요)에는 어떤 버전에서도 동작합니다.

## 설치

### 로컬 OCR (무료 — Python 3.12)

새 PC(3.14 + uv)는 따로 할 일이 없습니다 — `.venv`에 `requirements.txt`가 다 들어갑니다.
3.12를 직접 설치한 PC:

```powershell
py -3.12 -m pip install -r requirements.txt
py -3.12 -m playwright install chromium
```

PaddleOCR은 첫 실행 시 모델을 내려받느라 1~2분 걸릴 수 있습니다(이후에는
캐시 사용). 프로그램은 로그인/위임 단계 동안 백그라운드에서 미리 초기화합니다.

설치 확인(실제 위택스 이미지 6장으로 인식 테스트):

```powershell
py -3.12 -m pytest tests/test_captcha.py -q
```

### 2CAPTCHA (선택, 어떤 Python 버전에서도 동작)

```powershell
pip install requests
[Environment]::SetEnvironmentVariable("TWOCAPTCHA_API_KEY", "YOUR_API_KEY", "User")
```

https://2captcha.com 에서 회원가입 후 Settings > API Key 에서 키를 확인합니다.

## 환경변수

```powershell
$env:CAPTCHA_METHOD = "paddleocr"      # twocaptcha | paddleocr | ddddocr | auto(기본)
$env:CAPTCHA_TIMEOUT = "30"            # 2CAPTCHA 제한시간(초, 기본 20)
$env:CAPTCHA_RETRY = "5"               # 2CAPTCHA 업로드 재시도(기본 3)
$env:CAPTCHA_ANSWER_LENGTH = "6"       # 정답 자릿수(기본 6, 0이면 4~8자리 허용)
$env:CAPTCHA_DIGITS_ONLY = "1"         # 숫자만 정답으로 인정(기본 1)
$env:CAPTCHA_DEBUG_DIR = "C:\tmp\logs" # 마지막 캡처 저장 폴더(기본 프로그램 폴더\logs)
$app = (Get-ChildItem 지방세_v*.py).FullName
py $app
```

## 동작 방식 / 문제 해결

`wetax/captcha_browser.py`가 화면(메인 페이지와 iframe 모두)에서 CAPTCHA
입력칸을 찾고, 이미지 요소를 스크린샷해 `wetax/captcha.py`로 풀이한 뒤
입력칸에 한 글자씩 채우고 입력칸 근처의 [확인]을 누릅니다(없으면 Enter).
오답 alert/레이어가 뜨면 즉시 닫고 '새로고침' 후 재시도합니다.
입력창이 iframe 안에 있고 알림이 부모 화면에 뜨는 경우도 처리합니다.
자동 풀이는 최대 15회 시도하고, 모두 실패하거나 풀이 방법이 없으면 수동 입력을 안내합니다.

위임자 등록 후 납세자 선택·과세내역 수집 중 오류가 나면 2초, 4초 간격으로
조회 화면을 다시 열어 총 3회까지 시도합니다. 이미 완료한 위임자 등록과
증명서 발급 신청은 자동으로 반복하지 않습니다. 중지 요청이나 브라우저 종료 시에는
재시도를 종료하고, 정상 조회 결과가 0건인 경우에도 반복하지 않습니다.

- 인식이 계속 실패하면 `logs/captcha_debug_last.png`를 열어 엉뚱한 요소를
  캡처한 것은 아닌지 확인하세요.
- 고정 id(`#captchaImage` 등)가 없는 화면에서는 '새로고침' 글자 주변 요소를
  크기로 추정하는 휴리스틱을 씁니다. 실제 화면과 맞지 않으면
  `wetax/captcha_browser.py`의 `_IMAGE_SELECTORS`/`_INPUT_SELECTORS`에 실측
  선택자를 추가하세요.
