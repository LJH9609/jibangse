# 운영

## 전제

- Windows 10/11, 세무사 본인 PC.
- Google Chrome 설치(없으면 내장 Chromium으로 뜨지만 인증서 프로그램 호환이 안 될 수 있다).
- 위택스 공동인증서 로그인에 필요한 인증서 보안 프로그램이 이 PC에 설치돼 있고, 세무사 공동인증서가 등록돼 있어야 한다.
- 프로그램은 Python 3.12로 돈다(`paddlepaddle` 이 3.14 판을 내지 않는다). 새 PC는 Python 3.14(+`py` 런처)와 uv만 설치하면 된다 — 프로그램이 uv로 이 폴더에 3.12 가상환경(`.venv`)을 만들어 그 안에서 돈다. 3.12를 직접 설치한 PC(지금 PC)는 그대로 그 3.12로 돈다.

## 처음 설치 — 새 PC (Python 3.14 + uv)

```powershell
# 1) Python 3.14 와 uv
winget install Python.Python.3.14        # 이미 있으면 건너뜀
py -m pip install uv                     # 또는 winget install astral-sh.uv

# 2) 저장소 폴더에서 `지방세 실행.cmd` 를 더블클릭하면 끝.
#    처음 실행 때 uv 가 3.12 를 받아 .venv 를 만들고 requirements.txt 와 Chromium 을 설치한 뒤 프로그램을 띄운다(몇 분).
#    미리 준비만 하려면:
py -m wetax.python_launcher setup        # .venv 생성·설치(다시 부르면 requirements.txt 대로 갱신)
py -m wetax.python_launcher status       # 쓸 3.12 와 uv 위치 확인
```

- 3.12를 찾는 순서: 저장소 `.venv`(설치를 끝까지 마친 것만) → 직접 설치한 3.12(`py -3.12`, python.org 설치 위치, PATH의 `python3.12`) → 둘 다 없으면 uv로 `.venv` 생성.
- uv도 없으면 `py -m pip install uv` 안내를 남기고 멈춘다(종료 코드 2). 설치가 중간에 실패하면 종료 코드 1로 멈추며, `.venv` 를 지우고 다시 실행한다.
- `requirements.txt`·`uv-excludes.txt` 가 바뀌면 다음 실행 때 `.venv` 를 새로 만든다(`.venv\.wetax_ready` 에 설치한 목록의 해시를 적어 둔다). 받은 패키지는 uv 캐시에 있어 두 번째부터는 빠르다.
- `.venv` 는 커밋하지 않는다(`.gitignore`).
- `uv-excludes.txt` 의 패키지(`opencv-python`)는 설치하지 않는다. ddddocr(opencv-python)와 paddlex(opencv-contrib-python)가 같은 `cv2` 폴더에 깔려 서로 덮어쓰면 `import cv2` 가 깨진다(2026-12-14 uv 새 설치에서 실측). 3.12를 직접 설치한 PC의 pip 설치는 이 제외를 못 하므로 둘 다 깔린다(지금 PC는 그대로 동작).

## 처음 설치 — 3.12를 직접 설치한 PC (기존 방식)

```powershell
# 1) Python 3.12가 없으면 설치
py install 3.12
py -3.12 --version                      # 3.12.x 확인

# 2) 의존성 — requirements.txt 와 같은 목록
py -3.12 -m pip install -r requirements.txt

# 3) Playwright 브라우저 — 2) 이후에만 가능
py -3.12 -m playwright install chromium
```

PaddleOCR은 첫 풀이 때 모델을 내려받느라 1~2분 걸린다. 이후엔 캐시를 쓴다.

2CAPTCHA를 쓰려면(유료, 어떤 Python 버전에서도 동작) 공통 로그인 금고의 `twocaptcha` 카드에 API 키를 등록한다(`py -3.12 -m jhvault card twocaptcha`). 금고에 없을 때만 환경변수 `TWOCAPTCHA_API_KEY`를 예비로 사용한다:

```powershell
py -3.12 -m jhvault card twocaptcha      # requests 는 requirements.txt 에 들어 있다
```

공동인증서는 공통 로그인 금고의 `cert` 카드(전자신고·지방세 공용)에 등록한다. 앱 화면의 **[공동인증서 금고 설정]** 버튼이나 터미널 명령으로 등록할 수 있다:

```powershell
py -3.12 -m jhvault card cert
```

## 실행

```powershell
# 가장 쉬운 방법: 저장소 폴더의 `지방세 실행.cmd` 더블클릭
$app = (Get-ChildItem 지방세_v*.py).FullName
py $app         # 어떤 Python으로 띄워도 .venv 또는 설치된 3.12로 다시 뜬다
```

화면 없는 무인 일괄 실행(AI 세션·명단 엑셀, 비밀번호 인자 없음):

```powershell
py -m wetax.headless status                # 3.12가 아니면 .venv/설치된 3.12로 다시 뜬다(결과는 stdout, 안내는 stderr)
py -m wetax.headless run --excel <명단.xlsx> [--tax-filter 재산세]
```

`py -3.12 ...` 로 불러도 된다(3.12를 직접 설치한 PC).

EXE로 만들어 쓰지 않는다. 코드에 EXE 실행 시 경로 처리가 남아 있지만 현재 배포 방식은 스크립트 직접 실행이다.

창 제목과 [실행]·[일괄 실행]을 누를 때의 로그 첫 줄에 프로그램 버전(`APP_VERSION`, 예 `v1.0`)이 나온다. 문제를 보고할 때 그 줄을 함께 적으면 어느 버전으로 돌렸는지 바로 알 수 있다.

## 테스트

```powershell
py -3.12 -m pytest -q                         # 전체 (약 1~2분, OCR 실측 테스트 포함)
.venv\Scripts\python.exe -m pytest -q        # 새 PC(uv 가상환경) — pytest 는 requirements.txt 에 들어 있다
py -3.12 -m pytest tests/test_captcha.py -q   # 로컬 OCR 설치 확인
```

- 3.12로 돌린다(3.14에는 paddlepaddle 이 없어 OCR 시험이 건너뛰어진다).
- 3.14만 있는 새 PC 흉내 시험(`tests/test_python_launcher.py` 의 `Only314SimulationTests`): uv가 없으면 안내 후 멈추는지는 늘 돌고, uv가 3.12를 실제로 받아 `.venv` 를 만들고 그 안에서 다시 뜨는지는 `WETAX_UV_E2E=1`(네트워크로 3.12를 받음)일 때만 돈다.
- 브라우저 테스트는 Playwright Chromium이 필요하다(설치 3단계).
- OCR 실측 테스트는 OCR 엔진이 없으면 건너뛴다. IME 테스트는 Windows에서만 돈다.
- 인터프리터 재실행 실측 테스트는 3.12와 다른 버전(3.13/3.14)이 둘 다 있어야 돌고, 아니면 건너뛴다.

## 환경변수

| 이름 | 기본 | 의미 |
|---|---|---|
| `TWOCAPTCHA_API_KEY` | 없음 | 공통 로그인 금고 `twocaptcha` 항목이 없을 때만 예비로 사용하는 2CAPTCHA API 키 |
| `JHVAULT_HOME` | 자동 탐색 | 공통 로그인 금고(`jhvault`) 패키지 위치 재지정(시험·특수 배치용) |
| `JHVAULT_DIR` | `%LOCALAPPDATA%\JHLoginVault` | 공통 로그인 금고 데이터 폴더 경로 재지정(시험·격리용) |
| `JHVAULT_DISABLE` | 없음 | `1`이면 금고를 건너뛰고 기존 `config.json`·입력칸 폴백만 사용(긴급 회귀 전용, AI는 켜지 않음) |
| `WETAX_CONFIG_PATH` | `프로그램 폴더\config.json` | `config.json` 위치 재지정(시험·격리용) |
| `WETAX_LOG_DIR` | `프로그램 폴더\logs` | 진행 기록 파일 폴더 재지정(시험·격리용) |
| `CAPTCHA_METHOD` | `auto` | `twocaptcha` / `paddleocr` / `ddddocr` / `auto`(2CAPTCHA→PaddleOCR→ddddocr) |
| `CAPTCHA_TIMEOUT` | `20` | 2CAPTCHA 한 건 풀이 대기(초) |
| `CAPTCHA_RETRY` | `3` | 2CAPTCHA 업로드 재시도 |
| `CAPTCHA_ANSWER_LENGTH` | `6` | 정답 자릿수, `0`이면 4~8자 허용. 위택스는 6 |
| `CAPTCHA_DIGITS_ONLY` | `1` | `0`이 아니면 숫자만 정답 |
| `CAPTCHA_DEBUG_DIR` | `프로그램 폴더\logs` | 마지막 캡처 저장 위치. 앱이 시작 시 기본값을 넣는다 |
| `WETAX_NO_REEXEC` | 없음 | 설정하면 3.12 재실행·`.venv` 생성을 하지 않는다(현재 버전으로 억지로 돌림, 자동 풀이만 꺼짐) |
| `WETAX_UV_E2E` | 없음 | `1`이면 uv가 3.12를 실제로 받아 가상환경을 만드는 시험을 돌린다 |

## 프로그램이 만드는 파일

| 경로 | 내용 | 지워도 되나 |
|---|---|---|
| `.venv/` | uv로 만든 Python 3.12 가상환경(새 PC) | 됨 — 다음 실행 때 다시 만든다(몇 분) |
| `config.json` | 연도 범위, 인증서 순번, (선택) 암호화된 비밀번호 | 됨 — 다음 실행 때 기본값으로 시작 |
| `.browser_profile/` | 크롬 영구 프로필 | 앱을 닫은 뒤에만. 지우면 위택스 팝업·인증서 허용 설정을 다시 해야 한다 |
| `output/` | 과세증명서 PDF, (잠깐) 임시 위임자 엑셀 | PDF는 세무사가 직접 관리. 남아 있는 `위임자등록_*.xlsx`는 삭제 실패분이므로 지운다 |
| `logs/captcha_debug_last.png` | 마지막 CAPTCHA 캡처 | 됨 |
| `logs/crash.log` | 실행 시작 시각과, 프로그램이 통째로 죽었을 때의 스레드별 위치 | 됨. 비정상 종료 원인을 볼 때 쓴다 |
| `logs/wetax_<YYYYMMDD>.log` | 날짜별 진행 기록(성명은 명단 순번으로, 과세대상은 가려서 남김. 신청번호로 찾는다) | 됨. 자동으로 지우지 않는다 |

앱의 [저장 폴더 열기]가 `output/`을 연다(없으면 만든다).

## 배포

없다. 세무사 본인 PC에서 저장소를 그대로 실행한다. 업데이트는 git으로 받는다.

## 버전

- 버전은 앱 본체의 `APP_VERSION` 상수와 파일 이름(`지방세_<APP_VERSION>.py`)으로 나타낸다(`v<큰 번호>.<작은 번호>`). 동작이 바뀌는 변경을 `main`에 합칠 때 작은 번호를 올리고, 흐름이 크게 바뀌면 큰 번호를 올린다. 문서·테스트만 바뀌면 올리지 않는다.
- 같은 이름의 git 태그를 달아 "그 버전이 어느 커밋인지"를 남긴다: `git tag -a v1.1 -m "요약"` 뒤 `git push origin v1.1`.
- 버전을 올릴 때 파일 이름도 바꾼다: `git mv 지방세_v1.1.py 지방세_v1.2.py`. 사용자가 판을 파일 이름으로 바로 알아보게 하려는 것이다(결정 0013). 바로가기를 만들어 두었다면 동기화 뒤 새 이름으로 다시 걸어야 한다.

## 등록만 실행할 때 결과 확인

`HeadlessRunner.run(..., do_issue=False)` 또는 `wetax.headless run --no-issue`는 등록만 요청한다. 기존 위임자 목록에서 확인한 사람은 `완료`, 새 등록 요청은 `등록 결과 미확인`이다. 등록 성공 응답은 실측하지 않았으므로 추정하지 않는다. 화면 없는 실행은 브라우저를 닫는다. 위택스 위임자 목록에서 등록·동의 결과를 확인하고, 확인 전 재등록하지 않는다. 종료코드 0은 일괄 실행 자체의 종료이므로 개별 `results`를 반드시 읽는다. GUI에서도 미확인 명단은 보존한다.
