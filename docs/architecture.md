# 시스템 구성

Windows 데스크톱에서 도는 단일 프로세스 GUI 프로그램이다. 서버·DB는 없고, 사람이 보는 화면(Tk)과 실제 크롬 브라우저(Playwright)를 함께 띄워 위택스(www.wetax.go.kr)를 대신 조작한다. 외부로 나가는 통신은 위택스(브라우저 경유)와, 설정했을 때만 2CAPTCHA API 두 곳이다.

## 구성 요소와 의존 방향

```
지방세_v<버전>.py (앱)
 ├─ 시작 시 → wetax.python_launcher   : 3.12가 아니면 .venv/설치된 3.12(없으면 uv로 .venv 생성)로 다시 실행하고 현재 프로세스 종료
 ├─ App (Tk, 메인 스레드)             : 입력 폼·진행 로그·발급 항목 선택 표
 │    ├─ → wetax.ime                  : 이름 칸 한글 조합 글꼴 크기 동기화 (imm32)
 │    └─ 작업 큐(queue.Queue) ──→ 브라우저 스레드 1개
 └─ WetaxBot (브라우저 스레드 전용)
      ├─ → Playwright 영구 프로필 크롬 ──HTTPS──→ 위택스
      ├─ → pywinauto/win32 ──→ "전자 서명 작성" 인증서 창 (별도 Windows 창)
      └─ → wetax.captcha_browser ──→ wetax.captcha ──→ 2CAPTCHA(HTTP) / PaddleOCR / ddddocr
```

| 구성 요소 | 역할 | 의존 방향 |
|---|---|---|
| `지방세_v<버전>.py` `App` | 입력 검증, 설정 저장, 작업 투입, 선택 UI, 결과 알림, OCR 미리 적재 시작 | → WetaxBot, wetax.ime, wetax.captcha(`warm_up_solver`) |
| `지방세_v<버전>.py` `HeadlessRunner` | AI 세션용 화면 없는 일괄 처리. `App`의 일괄 흐름 메서드를 그대로 빌려 쓰고 화면 부분만 바꾼다(결정 0014). `_RunnerBot`이 조회 항목 고르기·PDF 경로 모으기 | → App 메서드(빌려 씀), WetaxBot |
| `지방세_v<버전>.py` `WetaxBot` | 로그인·위임자 등록·조회·발급·공식 인쇄본 저장 | → Playwright, win32, wetax.captcha_browser, wetax.official_print |
| `wetax.official_print` | 공식 프린터 버튼으로 렌더링한 쪽 이미지를 A4 PDF로 만들어 실제 쪽수와 빈 쪽 확인 | → Playwright, pypdfium2 |
| `지방세_v<버전>.py` 모듈 함수 | 서식 엑셀 생성, 주민번호 정규화, 비밀번호 암·복호화, config 입출력 | 없음 (파일·pywin32만) |
| `wetax.captcha_browser` | 화면(메인+iframe)에서 CAPTCHA 찾기·캡처·입력·확인·오답 처리 | → wetax.captcha, Playwright 객체(인자로 받음) |
| `wetax.captcha` | 이미지 bytes → 숫자 6자리 문자열 | → 2CAPTCHA/OCR 라이브러리 (모두 선택 설치) |
| `wetax.batch` | 일괄 처리 명단 엑셀 읽기·검사 → 사람 목록 | → openpyxl(선택 설치, 읽기 전용) |
| `wetax.credentials` | 공통 로그인 금고(`vault_link.py` → `jhvault`) 연결, 공동인증서·2CAPTCHA 이중 읽기, 잠금 연동, `Secret`·`SecretMasker` | → `vault_link` (`jhvault`, 선택) |
| `wetax.headless` | AI 세션·CLI용 고정 진입점(`py -3.12 -m wetax.headless`) | → `wetax.credentials`, `wetax.batch`, 동적 `지방세_v<버전>.py` |
| `wetax.run_log` | 진행 줄을 성명·과세대상을 가려 날짜별 파일에 덧붙임(예외를 내지 않음) | 없음 |
| `wetax.python_launcher` | 인터프리터 버전 확인·재실행 | 없음 |
| `wetax.ime` | Windows IME 조합창 글꼴 설정 | 없음 |

`wetax/` 패키지는 `지방세_v<버전>.py`를 절대 참조하지 않는다. 앱이 패키지를 쓰는 한 방향뿐이다.

## 스레드 경계

- 메인 스레드: Tk만. 브라우저 객체를 만지지 않는다.
- 브라우저 스레드: `_browser_loop`가 큐에서 `(함수, 인자)` 작업을 하나씩 꺼내 실행한다. 한 명 실행은 `_worker`, 명단 일괄 실행은 `_batch_worker`다. `HeadlessRunner`는 Tk가 없으므로 부른 스레드 하나에서 브라우저까지 다룬다. Playwright 동기 API는 만든 스레드에서만 쓸 수 있어서 브라우저를 소유한 이 스레드 하나가 앱 수명 내내 산다.
- 경계를 넘는 것: 메인→브라우저는 큐 작업과 `stop_event`, 브라우저→메인은 `self.after(0, …)`로 예약한 콜백(로그 추가, 메시지 창, 선택 표 그리기)뿐. 선택 표 결과는 `threading.Event` + 공유 리스트로 돌려받는다.
- 보조 스레드: `warm_up_solver`가 OCR 모델을 미리 적재한다(발급 단계를 켠 경우만).
- 창을 닫으면 큐에 `None`을 넣어 루프를 끝내고 브라우저를 닫는다. 최대 5초 기다린 뒤 창을 파괴한다.

## 대표 흐름: [실행] → PDF 저장

1. `on_run`: 이름·주민번호(13자리)·비밀번호 필수 확인, 연도 범위 검증, config.json 저장, 작업 투입. 브라우저 스레드가 없으면 만든다.
2. `_ensure_bot`: 이전 브라우저가 살아 있으면 비밀번호·순번만 갈아 끼워 재사용, 아니면 새 영구 프로필 크롬을 띄운다(설치된 Chrome 우선, 실패 시 내장 Chromium).
3. `login`: 메인 → 이미 로그인됐으면 끝. 아니면 로그인 페이지 → 공동인증서 버튼 → 인증서 창에 순번 선택·비밀번호 입력·확인 → 최대 3분 동안 "로그아웃" 링크를 기다린다.
4. (위임자 등록 선택 시) `is_delegate_registered`: 발급신청 페이지의 위임자 목록 팝업에서 이름+주민번호를 검색해(읽기만) 행이 있으면 등록을 건너뛴다. 없으면 서식 복사본 생성 → 위임자 등록 페이지에서 수임인 구분 "세무사"(`02`) → 업로드 → 위임자 검증 → 동의 체크 → 등록 → 임시 엑셀 삭제. 확인 자체가 실패하면 등록을 진행한다.
5. (발급 선택 시) `query_tax_items`: 발급신청 페이지 → 위임자 목록 팝업(iframe `cmnPopup_dlgp`)에서 납세자 검색(이름 셀 정확 일치 우선)·선택 → [발급대상 조회] → 3초 안에 관할칸이 안 보이면 CAPTCHA 자동 풀이, 실패 시 사람 입력 대기(최대 5분) → 관할 전국·세목 전체(전체 선택이 켜진 것 확인) → 연도마다 한 번씩 검색: 연도가 든 검색 요청의 응답을 보고 표가 두 번 연속 같게 읽히면 수집, 다른 연도인데 표가 그대로면 오류, 두 연도에 같은 납세번호가 나오면 처음 연도만 둔다. 이 단계만 최대 3회 재시도.
6. `_choose_items`: 메인 창 오른쪽에 연도별 표를 그리고 사용자의 체크를 기다린다.
7. `App._issue` → `issue_selected`: 연도별 재검색 → 선택 항목만 체크 → 실제 체크 상태 재확인 → (여러 연도면) 연도별로 다시 검색해 체크 유지 확인 → 별도 탭에서 제출 전 신청번호 목록 확보 → 확인 → 출력 옵션 체크 → 제출 → 신청내역 화면 이동 확인.
   - 체크 유지 확인에 실패하면 제출 없이 `SelectionNotRetained`를 올리고, `_issue`가 연도마다 `reopen_target_search`(발급신청 화면부터 조회 팝업까지 새로 열기, 조회와 같은 3회 재시도) → `issue_selected`(그 연도만) → `confirm_submission`을 반복한 뒤, 낸 순서대로 `print_request`로 출력한다.
8. 제출 직후 `confirm_submission`이 신청내역에서 제출 전 목록에 없던 새 민원 ID 행을 정확히 하나 찾아 그 ID를 확정한다. `print_request`는 그 ID 행의 민원상태가 '완료'가 될 때까지 기다린 뒤 [출력] → 뷰어의 공식 프린터 버튼 → 인쇄 이미지 수집 순으로 진행한다. 작성한 A4 PDF의 실제 쪽수와 빈 쪽 여부를 확인하고 `output/`에 저장한다. GUI 한 명 실행은 저장한 PDF를 모두 연다. `print_certificate`는 번호 확인과 출력을 이어 부르는 단축이다.
   - 출력 실패는 신청번호와 '신청 완료·출력 확인 필요'를 남긴다. 일괄 처리에서는 다음 신청을 계속 출력한다.
   - 일괄 처리(`_batch_worker`)는 사람마다 `_submit`(신청·ID 확정)만 하고 신청번호를 `pending`에 쌓는다. 5건이 되면 `_print_next`로 가장 먼저 낸 것부터 출력하고, 마지막 사람 뒤에 남은 것을 모두 출력한다.

## 일괄 처리 흐름

[명단 엑셀로 일괄 실행] → 파일 선택 → `wetax.batch.read_batch_list`로 전 행 검사 → 확인 창 → 작업 투입 → `_batch_worker`: 로그인 1회 → (등록 체크 시) 사람마다 위임자 목록 확인 → 미등록자만 서식 1개로 업로드, 실패하면 한 명씩 → (발급 체크 시) 사람마다 `ensure_logged_in`(세션이 풀렸으면 재로그인, 재로그인 실패면 일괄 처리 중단) → `query_tax_items` → 조회된 전부로 `_issue` → 사람별 결과 기록 → `_finish_batch`에서 요약 창·명단 파일 삭제 여부 결정. 단계 체크 값(등록/발급)은 버튼 핸들러가 메인 스레드에서 읽어 작업 인자로 넘긴다.

## 외부 시스템

| 대상 | 쓰는 방식 | 바뀌면 깨지는 것 |
|---|---|---|
| 위택스 화면 | 고정 URL 5개 + 요소 id(`#anmQlfcCd`, `#btnVerifyDlgp`, `#ctpv`, `#tblListIssuDtcnInq` 등) + jQuery 행 데이터(`txpmNo`, `cvlcptId`) | 요소 id·행 데이터 이름 변경 시 해당 단계가 오류로 멈춤 |
| 공동인증서 창 | 창 제목 "전자 서명 작성", ListBox/Edit/"확인" 버튼 구조 | 구조가 다르면 자동 입력 실패 → 사람이 직접 로그인 |
| 2CAPTCHA | `https://2captcha.com/api/upload`, `/api/res` | 키 없으면 건너뜀 |
| PaddleOCR / ddddocr | 로컬 모델 | 미설치면 건너뜀 |

## 디스크 위치 (모두 프로그램 폴더 기준)

프로그램 폴더는 스크립트가 있는 폴더(EXE로 굳힌 경우 실행 파일 폴더)다. `위임자등록서식.xlsx`(원본 서식, 커밋 대상), `output/`(PDF·임시 엑셀), `config.json`, `.browser_profile/`(크롬 영구 프로필), `logs/captcha_debug_last.png`, `logs/wetax_<YYYYMMDD>.log`(진행 기록).
