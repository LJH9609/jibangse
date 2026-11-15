# 위택스 위임자 등록·지방세 과세증명서 발급 자동화

세무사 한 명이 자기 Windows PC에서 쓰는 Tk GUI 프로그램(Python 3.12, 본체 `지방세_v<버전>.py` 약 1,900줄 + `wetax/` 패키지 약 1,500줄). 세무사 공동인증서로 위택스에 로그인해, 고객(위임자)을 위임 등록하고, 고객의 과세내역을 연도별로 조회해 고른 항목의 지방세 과세증명서를 발급·PDF로 저장한다. 명단 엑셀로 여러 고객을 한 번에 처리할 수도 있다. Playwright로 실제 크롬을 조작한다. 서버·DB·다중 사용자 없음 — 이 규모에 맞지 않는 구조(웹 서버, DB, 설정 프레임워크 등)를 들이지 않는다.

## 프로젝트 구조

```
.
├── CLAUDE.md / AGENTS.md          → 이 파일(같은 내용). 전체 개요와 최우선 규칙
├── 지방세_v<버전>.py                      → 앱 본체: GUI(App) + 위택스 조작(WetaxBot) + 서식 생성·비밀번호 저장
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
│           └── 0001~0013-*.md     → 개별 결정(배경·대안·결과)
├── wetax/
│   └── AGENTS.md                  → CAPTCHA 풀이·브라우저 처리, 명단 읽기, 3.12 재실행, IME 패키지 규칙
└── tests/                         → 오프라인 테스트(로컬 HTML, 실제 CAPTCHA 캡처 fixture)
```

## 최우선 규칙

1. **지정한 항목만, 한 번만 발급하고, 새 신청의 PDF만 저장한다.** 발급 직전 재확인, 제출 전 신청번호 기준선, 제출 1회, 새 민원 ID 정확히 1건 — 이 중 하나라도 어긋나면 멈춘다. 등록·제출을 자동 재시도하지 않는다.
2. **고객 주민번호와 인증서 비밀번호를 남기거나 내보내지 않는다.** 주민번호는 config·로그에 쓰지 않고 임시 엑셀은 즉시 지운다. 비밀번호는 DPAPI 암호문으로만 저장한다. `config.json`·`.browser_profile/`·`output/`·`logs/`는 커밋하지 않는다. 외부 전송은 CAPTCHA 이미지뿐이다.
3. **테스트는 오프라인이다.** 위택스·2CAPTCHA 접속, 실제 고객 정보 사용 금지. 커밋 전 `py -3.12 -m pytest -q` 전부 통과.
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

대화 중에 AI가 고객 과세증명서를 받을 때는 GUI를 띄우지 않고, 임시 스크립트에서 `지방세_v<버전>.py`의 `WetaxBot`을 `App._worker`와 같은 순서로 부른다. `docs/contracts.md`의 "API가 없다"는 다른 프로그램이 쓰는 공개 API가 없다는 뜻이고 이 방식을 막는 말이 아니다.

1. `py -3.12`로 실행한다. 저장소 폴더를 `sys.path`에 넣고 루트의 `지방세_v*.py`(하나뿐)를 찾아 `importlib.util.spec_from_file_location`으로 불러온다(이름이 한글이고 버전마다 바뀌어 `import`문으로는 못 부른다).
2. 인증서 비밀번호는 `load_config()`의 `cert_password`를 `_unprotect()`로 푼다(없으면 GUI에서 한 번 저장해야 한다). 순번은 `cert_index`. `config.json`은 바꾸지 않는다.
3. `warm_up_solver`를 데몬 스레드로 먼저 돌리고 `bot = WetaxBot(log, pw, cert_index, threading.Event())` → `bot.start()` → `bot.login()`.
4. `bot.is_delegate_registered(이름, 주민번호)`가 아니면 `make_delegate_excel()` → `bot.register_delegate()`, 끝나면 `finally`에서 임시 엑셀을 지운다.
5. `bot.query_tax_items(이름, 주민번호, 연도 목록, 대기함수)`로 조회하고 `세목명`으로 지정 항목만 고른다. 대기함수는 방지문자 자동 풀이가 실패했을 때 불리므로, 사용자에게 열린 브라우저에서 입력해 달라고 알린다(최대 5분 기다린다).
6. `bot.issue_selected(고른 항목)` 뒤 바로 `신청번호 = bot.confirm_submission(이름)`, 그다음 `bot.print_request(신청번호, 이름)`(둘을 이어 부르는 `print_certificate(이름)`도 된다). `SelectionNotRetained`가 나면 연도마다 `reopen_target_search()` → `issue_selected()` → `confirm_submission(이름)` 뒤 `print_request(신청번호, 이름, "YYYY년")`. 여러 사람이면 사람마다 신청·`confirm_submission`까지 먼저 하고 출력은 낸 순서대로 나중에 한다('완료' 대기 동안 다음 신청). `confirm_submission`은 다음 신청 전에 불러야 한다. 등록·발급은 재시도하지 않는다. 끝나면 `bot.close()`.
7. 여러 사람은 `login()`을 한 번만 하고, 사람마다 `bot.ensure_logged_in()`부터 4~6을 이어 한다(한 브라우저로 처리된다).
8. 조회 결과 행에는 세목명·과세대상·관할·부과년월만 있고 세액·납부 여부가 없다. 금액·납부 여부는 발급한 PDF(글자 추출 가능)로 본다.
9. 발급 전에 `output/`의 기존 과세증명서 PDF 본문을 읽어, 이미 받은 연도·항목은 다시 발급하지 않는다. PDF는 `output/`에 저장되므로 필요한 곳으로 복사한다.
10. 주민번호는 `normalize_rrn()`으로 맞춰 실행 인자로만 넘기고, 화면 출력(로그 콜백 포함)·파일에 남기지 않는다. 인증서 비밀번호도 출력하지 않는다.

## 문제가 생기면

바로 사용자에게 보고할 것(작업을 멈추고 알린다):
- 선택하지 않은 항목이 발급되거나, 한 고객의 한 발급 요청이 두 번 이상 제출될 수 있는 경로를 발견함
- 다른 신청·다른 고객의 PDF가 저장될 수 있는 경로를 발견함
- 주민번호·인증서 비밀번호가 파일·로그·커밋·외부 요청에 남거나 나갈 수 있는 경로를 발견함(평문 비밀번호 저장 포함)
- 실제 위택스에 접속하거나 실제 고객 정보를 쓰는 테스트·스크립트가 필요해 보임
- 위택스 화면이 바뀌어 발급 안전 확인(납세번호·민원 ID 읽기)을 할 수 없게 됨

그 밖의 문제(불편, 느림, 코드 정리 거리, 확인 못 한 위택스 동작)는 해결을 먼저 시도하고, 지금 풀 수 없으면 이유와 함께 `docs/tracking/findings.md`에 적는다.
