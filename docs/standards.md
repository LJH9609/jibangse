# 규칙

## 실행 환경

- 개발·테스트·실행은 Python 3.12 기준이다. OCR 패키지(paddlepaddle, ddddocr)가 3.13 이상을 지원하지 않는다.
- 테스트는 3.12로 돌린다: `py -3.12 -m pytest -q`(3.12를 직접 설치한 PC) 또는 `.venv\Scripts\python.exe -m pytest -q`(uv 가상환경). 다른 버전으로 돌리면 OCR 시험이 건너뛰어진다.
- 의존성은 `requirements.txt` 한 곳에 적는다. 새 PC의 `.venv`가 이 파일로 만들어진다.
- 대상 OS는 Windows뿐이다(DPAPI, win32 창 조작, imm32, `os.startfile`).

## 검증 게이트 (커밋 전)

- `py -3.12 -m pytest -q` 전부 통과. 실제 CAPTCHA 인식 테스트는 로컬 OCR이 없으면 건너뛰는데, 건너뛰었으면 커밋 메시지나 보고에 그렇게 적는다.
- 발급·신청내역·조회 재시도 로직을 바꾸면 `tests/test_issuance.py`의 해당 규칙 테스트가 같은 커밋에 있어야 한다. 새 안전 확인(멈춤 조건)을 추가하면 멈추는 경우의 테스트를 함께 넣는다.

## 테스트 작성

- 테스트는 오프라인이다. 위택스·2CAPTCHA에 접속하는 테스트, 실제 고객 이름·주민번호가 들어간 테스트는 금지.
- 브라우저 동작 테스트는 Playwright로 로컬 HTML(`page.set_content`)을 띄워 위택스 마크업을 흉내 낸다. 위택스 실측 마크업이 바뀌면 흉내 HTML도 같이 바꾼다.
- `tests/fixtures/wetax_captcha/*.png`는 파일 이름이 정답이다. 새 캡처를 넣을 때 이름을 정답 6자리로 짓는다.
- 저장소 루트의 `.py` 파일은 앱 본체 `지방세_v<버전>.py`와 공통 로그인 금고 연결 파일 `vault_link.py` 둘뿐이어야 한다. 테스트는 루트의 `지방세_v*.py`를 앱으로 불러오며, `vault_link.py`는 원본 저장소와 바이트 단위로 일치해야 한다.

## 모듈 경계

- `wetax/` 핵심 모듈(`batch`, `captcha`, `captcha_browser`, `credentials`, `ime`, `official_print`, `python_launcher`, `run_log`)은 앱 본체(`지방세_v<버전>.py`)를 import하지 않는다. 고정 진입점 `wetax/headless.py`만 실행 시점에 동적으로 `지방세_v*.py`를 불러 `HeadlessRunner`를 연결한다.
- `wetax/batch.py`는 명단을 읽고 검사하고, 빈 양식을 새로 만드는 것만 한다. 브라우저·GUI·파일 삭제를 하지 않는다. 사용자가 채운 명단 파일을 저장(쓰기)하는 코드는 금지 — 쓰기는 `make_template`의 새 빈 양식뿐이다.
- 빈 양식에 예시 데이터 행을 넣지 않는다. 예시 행을 지우지 않고 실행하면 그 행이 실제 처리 대상이 된다.
- openpyxl은 사용자 명단을 **읽는** 데만 쓴다. 위택스에 올리는 서식은 openpyxl로 만들지 않는다.
- `wetax/captcha.py`는 브라우저를 모른다(Playwright import 금지). 입력은 이미지 bytes, 출력은 문자열 또는 `None`.
- `wetax/captcha_browser.py`는 Playwright 객체를 인자로 받을 뿐 브라우저를 띄우지 않는다.

## 선택 설치 의존성

- 2CAPTCHA(`requests`), PaddleOCR, ddddocr, PIL, numpy, openpyxl은 없어도 앱이 떠야 한다. 이들은 함수·생성자 안에서 import하고 ImportError면 "사용 불가"로 처리한다. 파일 맨 위에서 import하면 규칙 위반이다.
- 필수 패키지(playwright, pywin32, pywinauto)를 추가·변경하면 앱 본체 머리 주석의 설치 명령과 `CAPTCHA_SETUP.md` 설치 절을 같이 고친다. 의존성 목록 파일은 따로 없다.

## 스레드

- Playwright 객체(`WetaxBot`의 page/ctx)는 브라우저 스레드에서만 만진다. 메인 스레드 코드(버튼 핸들러 등)에서 호출하면 규칙 위반이다.
- 브라우저 스레드에서 Tk 위젯을 직접 만지지 않는다. 반드시 `self.after(0, …)`로 넘긴다.
- Tk 변수 값(단계 체크 등)도 브라우저 스레드에서 `get()`하지 않는다. 버튼 핸들러가 메인 스레드에서 읽어 `_worker`/`_batch_worker`의 인자로 넘긴다.
- 중지 버튼이 브라우저를 닫으면 안 된다. 브라우저는 앱 창을 닫을 때만 닫는다.

## 대기와 중지

- 새로 만들거나 고치는 반복 대기(1초 이상 걸릴 수 있는 것)는 매 회 `check_stop()`을 부른다. 인증서 창 찾기처럼 `False`를 돌려주고 끝나는 함수는 `_stopped()`로 빠져나와도 된다.
- 팝업·iframe이 새로 붙는 것이나 대화상자를 기다리는 루프는 `time.sleep` 대신 `page.wait_for_timeout`을 쓴다. 이미 보이는 요소의 상태만 확인하는 루프(로그인 완료, 사람의 CAPTCHA 입력 대기)는 `time.sleep`도 괜찮다 — 확인 호출 자체가 이벤트를 처리한다.
- 넓은 `except Exception`이 `StopRequested`를 삼키면 안 된다. 넓게 잡는 곳 앞에 `except StopRequested: raise`를 둔다.
- 위택스 표를 읽어 결과를 정하는 단계(과세내역 검색, 위임자 목록 검색)는 고정 시간 뒤에 읽지 않는다. 요청의 응답(`_click_awaiting_response`)과 표가 두 번 연속 같게 읽히는 것 같은 완료 신호를 기다린 뒤 읽고, 신호를 못 보면 로그를 남기고 예전 고정 대기로 대신한다. 0건과 "아직 안 그려짐"을 구분할 수 없는 읽기를 새로 만들지 않는다(결정 0011).

## 재시도

- 여기서 재시도는 "위택스에 동작(클릭·제출·검색)을 다시 보내는 것"이다. 화면을 다시 읽기만 하는 폴링(신청내역 로딩 대기 등)이나 입력칸 값 보정은 재시도가 아니다.
- 재시도는 조회 단계(`query_tax_items`)와 CAPTCHA 풀이에만 있다. 위임자 [등록], 발급 [제출]을 다시 누르는 코드는 규칙 위반이다. 새 신청 확인은 읽기 폴링만 하고, 못 찾으면 오류로 멈춘다.
- 재시도 횟수·간격은 유한해야 한다(조회 3회, CAPTCHA 15회, 사람 입력 대기 5분).

## 식별

- 조회 행은 납세번호(`txpm:<txpmNo>`)로, 신청은 민원 ID로 구분한다. 행의 순서나 표시 문자열로 선택·출력 대상을 정하는 코드는 금지(납세번호가 없는 옛 표 구조의 대체 경로만 예외).

## 서식 엑셀

- `위임자등록서식.xlsx`는 위택스가 준 원본이다. openpyxl 등으로 다시 저장하지 않는다. 생성 코드는 zip 안의 `xl/sharedStrings.xml`만 바꾸고 나머지 파일은 bytes 그대로 복사한다.
- A3·B3는 공유 문자열 셀(`t="s"`)이어야 한다. 서식을 교체할 때 이 조건을 확인한다.

## 진행 기록 파일

- 진행 줄은 `App.log`·`HeadlessRunner.log`를 거쳐 `RUN_LOG`로만 파일에 쓴다. 성명·과세대상·주민번호를 가리지 않은 줄을 파일에 쓰는 코드는 금지. 새 실행 경로를 만들면 시작할 때 `RUN_LOG.begin`, 조회 직후 `RUN_LOG.hide_targets`를 부른다.
- 기록 실패가 작업을 멈추면 안 된다. `RunLog`의 메서드는 예외를 내지 않는다.

## 저장 파일 이름

- 출력물은 `OUT_DIR`(`프로그램 폴더/output`) 아래에만 쓴다. 경로는 `BASE_DIR` 기준으로 잡는다(현재 작업 폴더 기준 금지 — 더블클릭 실행 시 작업 폴더가 다르다).
- 이름 형식: `위임자등록_<이름>_<YYYYMMDD_HHMMSS>.xlsx`, `지방세과세증명서_<이름>_<YYYYMMDD_HHMMSS>.pdf`.

## 문구

- 사용자에게 보이는 문구(로그·메시지 창·예외 메시지)는 한국어로 쓴다. 예외 메시지는 그대로 오류 창에 뜨므로, 사용자가 다음에 할 일을 알 수 있게 쓴다.

## 버전

- 버전은 앱 본체의 `APP_VERSION`과 파일 이름 `지방세_<APP_VERSION>.py` 두 곳에 같게 적는다. 창 제목과 실행 로그 첫 줄에도 나온다. 동작이 바뀌는 변경을 `main`에 합칠 때 둘을 함께 올리고(`git mv`로 이름 바꾸기) 같은 이름의 git 태그를 단다(`docs/operations.md` "버전", 결정 0013).
- 둘이 다르면 `tests/test_issuance.py`의 `test_file_name_matches_app_version`이 실패한다.
- 문서에서 앱 본체는 버전을 빼고 `지방세_v<버전>.py`로 적는다. 버전마다 문서를 고치지 않으려는 것이다.
