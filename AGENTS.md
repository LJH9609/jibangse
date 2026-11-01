# 위택스 위임자 등록·지방세 과세증명서 발급 자동화

세무사 한 명이 자기 Windows PC에서 쓰는 Tk GUI 프로그램(Python 3.12, 본체 `지방세.py` 약 1,900줄 + `wetax/` 패키지 약 1,500줄). 세무사 공동인증서로 위택스에 로그인해, 고객(위임자)을 위임 등록하고, 고객의 과세내역을 연도별로 조회해 고른 항목의 지방세 과세증명서를 발급·PDF로 저장한다. 명단 엑셀로 여러 고객을 한 번에 처리할 수도 있다. Playwright로 실제 크롬을 조작한다. 서버·DB·다중 사용자 없음 — 이 규모에 맞지 않는 구조(웹 서버, DB, 설정 프레임워크 등)를 들이지 않는다.

## 프로젝트 구조

```
.
├── CLAUDE.md / AGENTS.md          → 이 파일(같은 내용). 전체 개요와 최우선 규칙
├── 지방세.py                      → 앱 본체: GUI(App) + 위택스 조작(WetaxBot) + 서식 생성·비밀번호 저장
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
│           └── 0001~0011-*.md     → 개별 결정(배경·대안·결과)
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
- 일괄 처리(`_batch_worker`, `_register_batch`, `_finish_batch`, `wetax/batch.py`, 여러 행 서식 생성)를 고치기 전: `docs/business-rules.md` "명단 엑셀 일괄 처리"와 "발급 규칙", 결정 `0001`, `0005`, `0009`, `0010`. 명단 파일 삭제 조건을 넓히면 중복 발급·개인정보 문제가 생긴다.
- 비밀번호 저장·config·임시 파일을 고치기 전: `docs/security.md` "비밀번호 관리"와 "임시 위임자 엑셀", 결정 `0007-*`.
- 조회·등록 사전 확인(`open_target_search`, `_open_delegate_popup`, `search_year`, `collect_tax_items`, `is_delegate_registered`)을 고치기 전: `docs/business-rules.md` "조회 규칙"과 "위임자 등록 규칙", 결정 `0010`, `0011`, `tests/test_issuance.py`의 `WetaxFlowTests`. 표를 고정 시간 뒤에 읽는 코드로 되돌리면 누락이 생긴다.
- 위택스 화면 선택자가 안 맞아 멈출 때: `docs/engineering-notes.md` "위택스 화면"과 끝의 체크리스트.
- CAPTCHA 인식이 안 될 때: `docs/engineering-notes.md` "CAPTCHA", `logs/captcha_debug_last.png`.
- 스레드·중지·브라우저 재사용을 고치기 전: `docs/architecture.md` "스레드 경계", 결정 `0004`.
- 테스트가 GUI를 띄우며 끝나면: 3.12가 아닌 Python으로 돌린 것이다(`docs/operations.md` "테스트").

## 문제가 생기면

바로 사용자에게 보고할 것(작업을 멈추고 알린다):
- 선택하지 않은 항목이 발급되거나, 한 고객의 한 발급 요청이 두 번 이상 제출될 수 있는 경로를 발견함
- 다른 신청·다른 고객의 PDF가 저장될 수 있는 경로를 발견함
- 주민번호·인증서 비밀번호가 파일·로그·커밋·외부 요청에 남거나 나갈 수 있는 경로를 발견함(평문 비밀번호 저장 포함)
- 실제 위택스에 접속하거나 실제 고객 정보를 쓰는 테스트·스크립트가 필요해 보임
- 위택스 화면이 바뀌어 발급 안전 확인(납세번호·민원 ID 읽기)을 할 수 없게 됨

그 밖의 문제(불편, 느림, 코드 정리 거리, 확인 못 한 위택스 동작)는 해결을 먼저 시도하고, 지금 풀 수 없으면 이유와 함께 `docs/tracking/findings.md`에 적는다.
