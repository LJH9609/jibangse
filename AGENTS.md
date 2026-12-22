# 위택스 위임자 등록·지방세 과세증명서 발급 자동화

세무사 한 명이 자기 Windows PC에서 쓰는 Tk GUI 프로그램(Python 3.12, 본체 `지방세_v<버전>.py` 약 1,900줄 + `wetax/` 패키지 약 1,500줄). 세무사 공동인증서로 위택스에 로그인해, 고객(위임자)을 위임 등록하고, 고객의 과세내역을 연도별로 조회해 고른 항목의 지방세 과세증명서를 발급·PDF로 저장한다. 명단 엑셀로 여러 고객을 한 번에 처리할 수도 있다. Playwright로 실제 크롬을 조작한다. 서버·DB·다중 사용자 없음 — 이 규모에 맞지 않는 구조(웹 서버, DB, 설정 프레임워크 등)를 들이지 않는다.

## 프로젝트 구조

```
.
├── CLAUDE.md / AGENTS.md          → 이 파일(같은 내용). 전체 개요와 최우선 규칙
├── 지방세_v<버전>.py              → 앱 본체: GUI(App) + 위택스 조작(WetaxBot) + 서식 생성 + HeadlessRunner
├── 지방세 실행.cmd                → 더블클릭 실행(어떤 Python이든 3.12로 다시 뜬다)
├── requirements.txt               → 의존성 목록(새 PC의 uv 3.12 가상환경 .venv 가 이것으로 만들어진다)
├── uv-excludes.txt                → uv 설치에서 뺄 패키지(opencv-python, cv2 충돌 방지)
├── vault_link.py                  → 공통 로그인 금고(jhvault) 경량 연결 파일(원본과 바이트 일치)
├── 위임자등록서식.xlsx            → 위택스 원본 업로드 서식(다시 저장 금지)
├── CAPTCHA_SETUP.md               → 사용자용 CAPTCHA 설치·설정 안내
├── docs/
│   ├── architecture.md            → 구성 요소, 스레드 경계, [실행]→PDF 전체 흐름, 외부 의존
│   ├── business-rules.md          → 등록·조회·발급 업무 규칙과 멈춤 조건
│   ├── security.md                → 주민번호·인증서 비밀번호·PDF 처리, 로그인 실패 경로
│   ├── standards.md               → 반드시 지킬 규칙(검증, 모듈 경계, 스레드, 재시도, 식별)
│   ├── engineering-notes.md       → 위택스 화면·CAPTCHA·인증서 창·IME 함정과 대응
│   ├── operations.md              → 설치 순서, 실행, 테스트, 환경변수, 생성 파일
│   ├── contracts.md               → GUI 입력, 업로드 서식, 출력 파일, config.json 형식
│   └── tracking/
│       ├── status.md              → 완료/검증 상태와 남은 일(우선순위)
│       ├── findings.md            → 아직 못 푼 문제
│       └── decisions/
│           ├── index.md           → 결정 목록
│           └── 0001~0019-*.md     → 개별 결정(배경·대안·결과)
├── wetax/
│   └── AGENTS.md                  → CAPTCHA 풀이·브라우저 처리, 명단 읽기, 3.12 재실행, IME 패키지 규칙
└── tests/                         → 오프라인 테스트(로컬 HTML, 실제 CAPTCHA 캡처 fixture)
```

## 최우선 규칙

1. **지정한 항목만, 한 번만 발급하고, 새 신청의 PDF만 저장한다.** 발급 직전 재확인, 제출 전 신청번호 기준선, 제출 1회, 새 민원 ID 정확히 1건 — 이 중 하나라도 어긋나면 멈춘다. 등록·제출을 자동 재시도하지 않는다.
2. **고객 주민번호와 인증서 비밀번호를 남기거나 내보내지 않는다.** 주민번호는 config·로그에 쓰지 않고 임시 엑셀은 즉시 지운다. 공동인증서 비밀번호와 2CAPTCHA API 키는 공통 로그인 금고(`%LOCALAPPDATA%\JHLoginVault`)에서 먼저 읽고(없을 때만 기존 `config.json`·환경변수를 예비로 사용), 불투명 `Secret.use()`와 `SecretMasker`로만 다룬다. AI는 비밀번호를 복호화하거나 인자로 넘기지 않는다. `config.json`·`.browser_profile/`·`output/`·`logs/`는 커밋하지 않는다. 외부 전송은 CAPTCHA 이미지뿐이다.
3. **테스트는 오프라인이다.** 위택스·2CAPTCHA 접속, 실제 고객 정보 사용 금지. 커밋 전 3.12로 `-m pytest -q` 전부 통과(`py -3.12` 또는 `.venv\Scripts\python.exe`).
4. **Playwright 객체는 브라우저 스레드에서만 쓰고, 새로 만드는 대기 루프는 매 회 중지를 확인한다.** `StopRequested`를 삼키지 않는다.
5. **위임자 서식은 zip 안 공유 문자열만 바꾼다.** openpyxl 등으로 다시 저장하면 위택스가 거부한다.

전체 규칙은 `docs/standards.md`.

## 작업 전 읽을 것

- 항상: `docs/standards.md`, `docs/engineering-notes.md`, 건드리는 곳이 `wetax/`면 `wetax/AGENTS.md`.
- 발급·신청내역·PDF 출력(`issue_selected`, `_read_application_rows`, `_find_submitted_row`, `print_certificate`)을 고치기 전: `docs/business-rules.md` "발급 규칙", `docs/tracking/decisions/0005-*`, `0006-*`, `0008-*`, 그리고 `tests/test_issuance.py`의 해당 테스트.
- 일괄 처리(`_batch_worker`, `_register_batch`, `_finish_batch`, `wetax/batch.py`, 여러 행 서식 생성)를 고치기 전: `docs/business-rules.md` "명단 엑셀 일괄 처리"와 "발급 규칙", 결정 `0001`, `0005`, `0009`, `0010`, `0012`. 명단 파일 삭제 조건을 넓히면 중복 발급·개인정보 문제가 생긴다.
- 비밀번호 저장·config·임시 파일을 고치기 전: `docs/security.md` "비밀번호 관리"와 "임시 위임자 엑셀", 결정 `0007-*`.
- 조회·등록 사전 확인(`open_target_search`, `_open_delegate_popup`, `search_year`, `collect_tax_items`, `is_delegate_registered`)을 고치기 전: `docs/business-rules.md` "조회 규칙"과 "위임자 등록 규칙", 결정 `0010`, `0011`, `tests/test_issuance.py`의 `WetaxFlowTests`. 표를 고정 시간 뒤에 읽는 코드로 되돌리면 누락이 생긴다.
- 위택스 화면 선택자가 안 맞아 멈출 때: `docs/engineering-notes.md` "위택스 화면"과 끝의 체크리스트.
- CAPTCHA 인식이 안 될 때: `docs/engineering-notes.md` "CAPTCHA", `logs/captcha_debug_last.png`.
- 스레드·중지·브라우저 재사용을 고치기 전: `docs/architecture.md` "스레드 경계", 결정 `0004`.
- 테스트가 GUI를 띄우며 끝나면: 3.12가 아닌 Python으로 돌린 것이다(`docs/operations.md` "테스트").

## AI 세션에서 조회·발급할 때

대화 중에 AI가 고객 과세증명서를 받을 때는 GUI를 띄우지 않고 `wetax.headless` 또는 `지방세_v<버전>.py`의 `HeadlessRunner`를 부른다(결정 0014). [명단 엑셀로 일괄 실행]과 같은 코드라서 위임 확인·등록 → 사람마다 신청만 → 출력은 낸 순서대로 나중에(신청 먼저·출력 나중, 결정 0012)가 그대로 지켜진다. 한 사람이어도 이것을 쓴다. 신청·출력 순서를 임시 스크립트에서 다시 짜지 않는다(사람마다 신청하고 바로 출력을 기다리게 짜서 대기 시간이 사람 수만큼 쌓인 일이 있다). `docs/contracts.md`의 "API가 없다"는 다른 프로그램이 쓰는 공개 API가 없다는 뜻이고 이 방식을 막는 말이 아니다.

1. Python 3.12로 실행한다: 3.12를 직접 설치한 PC는 `py -3.12`, 3.14만 있는 PC는 저장소의 `.venv\Scripts\python.exe`(uv로 만든 3.12, 없으면 `py -m wetax.python_launcher setup`으로 만든다). CLI `py -m wetax.headless status|run`은 어떤 Python으로 불러도 3.12로 다시 뜬다. 고정 진입점 `wetax.headless`(`run_headless` 함수 또는 CLI)를 쓰거나 `지방세_v*.py`의 `HeadlessRunner`를 불러 `runner.run(people)`만 호출한다.
2. **AI는 비밀번호를 절대 복호화하거나 다루지 않는다.** `load_config()`·`_unprotect()`로 비밀번호를 꺼내지 않고, `runner.run(people)`처럼 비밀번호·인증서 순번 인자 없이 호출한다(비밀번호를 인자로 주면 오류로 차단된다). 프로그램 내부가 공통 로그인 금고 `cert` 항목(없을 때만 `config.json` 예비)에서 직접 꺼내 `Secret.use()`로 인증서 창에 입력한다. **AI는 `JHVAULT_DISABLE=1`을 켜지 않는다.**
   - 미등록(`result["fatal"] == "NEED_LOGIN cert"`, 종료 코드 `3`)이면 `py -3.12 -m jhvault card cert`를 안내해 사용자가 별도 카드 창에 직접 입력하도록 요청한 뒤 다시 실행한다.
   - 잠금 방지(`result["fatal"] == "AUTH_BLOCKED cert"`, 종료 코드 `4`)이면 **다시 시도하지 않고** 사용자에게 로그인 금고(`py -3.12 -m jhvault card cert`)에서 비밀번호를 바꿔 저장하거나, 비밀번호가 맞다면 카드 상단의 「그대로 한 번 더 시도 (잠금 해제)」를 눌러 달라고 요청한다.
3. 발급 전에 `output/`의 기존 과세증명서 PDF 본문을 읽어, 이미 받은 연도·항목은 다시 발급하지 않는다.
4. 호출 예시:
   - Python: `from wetax.headless import run_headless` → `result = run_headless([(이름, 주민번호, [연도, ...]), ...], log=print, select=고르는함수)`
   - 또는 `runner = HeadlessRunner(log, select=고르는함수)` → `people = runner.make_people([(이름, 주민번호, [연도, ...]), ...])` → `result = runner.run(people)`
   - CLI: `py -m wetax.headless status` / `py -m wetax.headless run --excel <명단.xlsx> [--tax-filter 재산세]`
   - `select`는 조회 항목 dict(`세목명`·`과세대상`·`관할`·`부과년월`·`year`)를 받아 발급할지 돌려준다. 예: 재산세만 `lambda it: "재산세" in it["세목명"]`. 빼면 일괄 실행처럼 조회된 전부를 발급한다.
   - 조회된 항목은 모두 `조회: 이름 | 연도 | 세목명 | 과세대상 | 관할 | 부과년월` 줄로 로그에 나온다(고르지 않은 것도). 세액·납부 여부는 없으니 발급한 PDF(글자 추출 가능)로 본다.
   - `log`는 문자열 하나를 받는 함수다(`SecretMasker`로 자동 감싸짐). 방지문자 자동 풀이가 실패하면 `[사람 필요]` 줄이 나오니 사용자에게 열린 브라우저에서 입력해 달라고 알린다(최대 5분 기다린다).
5. `result`는 `{"results": [(번호, 이름, 상태, 설명)], "pdfs": {이름: [경로]}, "stopped", "fatal", "exit_code"}`. 상태는 완료 / 발급 없음 / 등록 결과 미확인 / 신청 완료·출력 확인 필요 / 조회 건수 확인 필요 / 실패 / 중지 / 미처리. 등록만 실행한 경우 새 요청은 등록 결과 미확인, 기존 목록에서 등록을 확인한 경우만 완료다. 종료코드 0은 일괄 실행 종료이며 개별 results 상태를 반드시 확인한다. 등록 결과 미확인은 위택스 위임자 목록에서 등록·동의 결과를 확인하고, 확인 전 재등록하지 않는다. **조회 건수 확인 필요**는 신청·저장은 했지만 읽은 행 수가 화면의 "총 N건"과 다르거나, 그 문구가 없는데 다음 쪽이 있거나, 건수를 읽지 못해 빠진 항목이 있을 수 있다는 뜻이다(결정 0018). 완료로 보고하지 말고 사용자에게 알리며, 그대로 다시 실행하지 않는다(중복 신청). 출력 확인이 필요하거나 출력 전에 중지된 신청은 위택스 신청내역에서 같은 신청번호로 확인·출력한다. 등록·발급은 재시도하지 않는다. 브라우저는 `run`이 끝날 때 닫는다.
6. 공식 인쇄본 PDF는 `output/`에 저장되므로 `result["pdfs"]`의 경로를 필요한 곳으로 복사한다. 인쇄본은 뷰어가 그린 페이지 이미지(수동 인쇄 실측 400 DPI)로, 검색·복사할 텍스트 층이 없다. 내용을 읽을 때는 쪽 이미지를 보거나 OCR(이미지에서 글자 인식)을 쓴다. OCR로 읽은 금액·문서확인번호는 쪽 이미지와 대조한다.
7. 주민번호는 실행 인자로만 넘기고, 화면 출력(로그 콜백 포함)·파일에 남기지 않는다. `HeadlessRunner`와 `WetaxBot`은 `SecretMasker`로 로그·예외에서 비밀값과 주민번호를 자동 가린다. 같은 로그가 `logs/wetax_<YYYYMMDD>.log`에도 남는데(결정 0019), 성명은 명단 순번으로, 과세대상은 가림 표시로 바뀌고 신청번호는 남는다. 지난 실행을 확인할 때 이 파일을 본다. `log`로 따로 받은 줄에는 성명·주소가 그대로 있으니 파일로 저장하지 않는다.

## 문제가 생기면

바로 사용자에게 보고할 것(작업을 멈추고 알린다):
- 선택하지 않은 항목이 발급되거나, 한 고객의 한 발급 요청이 두 번 이상 제출될 수 있는 경로를 발견함
- 다른 신청·다른 고객의 PDF가 저장될 수 있는 경로를 발견함
- 주민번호·인증서 비밀번호가 파일·로그·커밋·외부 요청에 남거나 나갈 수 있는 경로를 발견함(평문 비밀번호 저장 포함)
- 실제 위택스에 접속하거나 실제 고객 정보를 쓰는 테스트·스크립트가 필요해 보임
- 위택스 화면이 바뀌어 발급 안전 확인(납세번호·민원 ID 읽기)을 할 수 없게 됨

그 밖의 문제(불편, 느림, 코드 정리 거리, 확인 못 한 위택스 동작)는 해결을 먼저 시도하고, 지금 풀 수 없으면 이유와 함께 `docs/tracking/findings.md`에 적는다.
