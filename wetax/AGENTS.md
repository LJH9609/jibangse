# wetax 패키지

## 맡는 일

- `captcha.py`: CAPTCHA 이미지 bytes → 정답 문자열. 전처리(흰 배경 합성, 유채색 선 제거, 확대), 풀이 수단(2CAPTCHA, PaddleOCR, ddddocr), 정답 형식 검사, 프로그램 전체 공유 풀이기(`get_solver`).
- `captcha_browser.py`: Playwright page를 받아 화면(메인+모든 iframe)에서 CAPTCHA를 찾고, 캡처·입력·[확인]·오답 알림 닫기·새로고침을 반복하는 `solve_and_fill_captcha`.
- `batch.py`: 일괄 처리 명단 엑셀(A 이름, B 주민번호, C 시작연도, D 끝연도)을 읽어 모든 행을 검사하고 `Person(row, name, rrn, years)` 목록을 돌려준다. 틀린 행이 하나라도 있으면 `BatchListError(errors=[행별 사유])`. `make_template(path)`는 빈 명단 양식(머리글, 텍스트 형식 주민번호 칸, 연도 입력 제한, `작성 방법` 시트)을 새로 만든다.
- `credentials.py`: 공통 로그인 금고(`vault_link.py` → `jhvault`) 연결, 공동인증서(`cert`)·2CAPTCHA(`twocaptcha`) 이중 읽기, 잠금(`AUTH_BLOCKED`·`auth_rejected`) 연동, 불투명 `Secret` 및 `SecretMasker` 마스킹.
- `headless.py`: AI 세션·CLI용 고정 진입점(`py -3.12 -m wetax.headless status|run`, `run_headless`). 비밀번호 인자를 일절 받지 않으며 실행 시점에 `지방세_v*.py`의 `HeadlessRunner`를 동적으로 불러 연결한다.
- `run_log.py`: 진행 줄을 `logs/wetax_<YYYYMMDD>.log`에 덧붙이는 `RunLog`. 성명은 명단 순번으로 바꾸고 과세대상·주소·주민번호 조각을 가린다. 어떤 메서드도 예외를 내지 않는다.
- `python_launcher.py`: 3.12가 아니면 3.12로 다시 실행. 저장소 `.venv`(uv로 만든 3.12) → 직접 설치한 3.12 순으로 찾고, 없으면 uv로 `.venv`를 만든다(`py -m wetax.python_launcher setup|status`).
- `ime.py`: Tk 위젯의 Windows IME 조합 글꼴 맞추기.

## 맡지 않는 일

- 위택스 로그인·위임자 등록·조회·발급·PDF 추출 — 앱(`지방세_v<버전>.py`의 `WetaxBot`) 몫이다. 이 패키지에 위택스 업무 URL이나 발급 화면 선택자를 넣지 않는다.
- 브라우저 띄우기·닫기, 스레드 관리, GUI 메시지 창.
- 사람 입력 폴백 — `solve_and_fill_captcha`가 `False`를 돌려주면 호출자가 사람에게 요청한다.
- `지방세_v<버전>.py` import 금지(고정 진입점 `wetax/headless.py`의 실행 시점 동적 로더만 예외).

## 지켜야 할 것

- 명단 검사는 전부 모아서 한 번에 알린다(첫 오류에서 멈추지 않는다). 부분 목록을 돌려주는 경로는 없다 — 틀린 행이 있으면 아무도 처리하지 않는다.
- 명단 파일은 `read_only=True`로 열고 닫는다. 저장하지 않는다. 양식은 예시 데이터 없이 머리글만 둔다 — 빈 양식을 읽으면 "처리할 사람이 없습니다"가 나와야 한다. 양식 머리글·열 순서를 바꾸면 `parse_rows`의 열 해석과 `작성 방법` 안내를 같이 바꾼다. 주민번호를 오류 문구에 넣지 않는다(행 번호로만 가리킨다).

- 정답 형식: 기본은 숫자 정확히 6자리. `is_valid_answer`를 통과하지 못한 값은 입력칸에 넣지 않는다. 풀이기 전체도 형식에 맞는 첫 답만 돌려준다.
- CAPTCHA 이미지는 화면 요소 스크린샷(또는 `data:` URI, canvas `toDataURL`)으로만 얻는다. `img.src`를 HTTP로 다시 받는 코드는 금지 — 서버가 새 문제를 발급한다.
- 투명 배경 이미지는 풀이 전에 반드시 흰 배경에 합성한다. 2CAPTCHA로 보낼 때도.
- 외부로 보내는 것은 CAPTCHA 이미지뿐. 다른 화면 캡처나 페이지 내용을 보내지 않는다.
- OCR·requests·PIL·numpy는 함수/생성자 안에서 import하고 ImportError면 `is_available() == False`. 설치 안 된 PC에서도 패키지 import가 성공해야 한다.
- `solve_and_fill_captcha`는 매 시도와 대기마다 `check_stop()`을 부르고, 그 예외를 삼키지 않는다. 등록한 dialog 리스너는 `finally`에서 뗀다. 최대 시도 횟수를 넘겨 돌지 않는다.
- 오답 알림은 메인과 모든 iframe에서 찾아 닫는다(입력은 iframe, 알림은 부모일 수 있다).
- [확인] 찾기는 입력칸 조상 방향(6단계까지) 가장 가까운 확인·조회·검색·입력·확인하기·검증 버튼이 우선이다. 새로고침·음성·닫기·취소는 절대 누르지 않는다. 조상에서 못 찾으면 버튼을 누르지 않고 Enter를 친다. 화면 전체에서 "확인" 버튼을 찾는 대체 경로는 발급신청 화면의 다른 [확인]을 누를 수 있어 없앴다 — 다시 넣지 않는다.
- `CaptchaSolver.solve(image_data, check_stop=None)`: 수단 사이와 2CAPTCHA 대기 중(0.25초마다) `check_stop`을 부르고, 그 예외를 삼키지 않고 원래 예외 그대로 올린다. 풀이 수단 안의 `except Exception`이 중지 예외를 먹지 않도록 내부에서는 `_StopSignal`(BaseException)로 감싼다. `check_stop` 인자를 받지 않는 수단도 그대로 동작해야 한다(시그니처를 보고 넘긴다).
- 2CAPTCHA 주소는 `https://`만 쓴다.
- `reexec_if_needed`: 이미 3.12, EXE로 굳힌 실행, `WETAX_NO_REEXEC` 설정 중 하나면 아무것도 안 한다. 자식 프로세스에는 `WETAX_NO_REEXEC=1`을 넣는다. 3.12를 못 찾으면 uv로 `.venv`를 만들고(`requirements.txt` 설치, playwright가 있으면 Chromium까지), uv가 없으면 설치 안내 후 종료 코드 2, 설치 실패면 1로 멈춘다(현재 버전으로 조용히 계속하지 않는다). 설치를 끝까지 마친 `.venv`만 쓴다(`.venv/.wetax_ready`에 requirements.txt 해시). `module=`을 주면 `python -m 모듈`로 다시 실행하고 저장소를 `PYTHONPATH`에 넣는다(`wetax.headless`의 `main`이 이것을 부른다). 앱 본체는 `__name__ == "__main__"`일 때만 재실행한다 — 다른 코드가 불러올 때 GUI가 뜨지 않게.
- `get_solver`는 잠금 아래에서 한 번만 풀이기를 만든다(OCR 초기화가 1~2분).

## 구현 방식

- 선택자 목록(`_IMAGE_SELECTORS`, `_INPUT_SELECTORS`, `_REFRESH_SELECTORS`)은 위택스 실측 선택자가 맨 앞, 일반 패턴이 뒤. 새 화면에서 실측한 선택자는 앞쪽에 넣는다.
- 고정 id가 없을 때의 대체 경로는 "새로고침" 글자 leaf 요소를 기준으로 형제/조상을 훑는 JS다. 찾은 입력칸은 `data-wetax-captcha-target` 속성으로 표시해 두고 [확인] 찾기에서 기준점으로 쓴다.
- 풀이 수단 순서는 `CAPTCHA_METHOD`로 고르고, 수단마다 `is_available()`로 건너뛴다. 새 수단은 `CaptchaMethod`를 상속해 `solve`/`is_available`를 구현하고 `CaptchaSolver.__init__`의 순서에 넣는다.
- PaddleOCR은 인식 전용 모듈 우선, 파이프라인은 `enable_mkldnn=False`로 여러 생성자 인자 조합을 차례로 시도(버전 차이 흡수).
- 디버그 캡처는 `CAPTCHA_DEBUG_DIR/captcha_debug_last.png` 한 장을 덮어쓴다.

## 테스트

- `tests/test_captcha.py`: 정답 정규화(헷갈리는 글자 보정), 6자리 형식, 투명 배경 합성, 선 제거, 확대, 디버그 저장, 첫 유효 답 선택, 2CAPTCHA https 사용, 2CAPTCHA 대기 중 중지가 2초 안에 전달됨, `check_stop` 없는 수단 호환, 실제 위택스 캡처(`tests/fixtures/wetax_captcha/<정답>.png`) 인식률 — 6장 중 4장 이상.
- `tests/test_captcha_browser.py`: 로컬 HTML로 위택스 마크업 재현. 이미지 재다운로드 금지, id 없는 화면의 대체 탐색, iframe 안 CAPTCHA, 새로고침 후 새 src 대기, [확인] 버튼 우선순위와 새로고침/음성 제외, 화면의 다른 [확인]은 누르지 않고 Enter, 풀이 중 중지 전달, 레이어 알림 닫기, 오답 시 재시도, 6자리 아닌 답 거부, iframe 입력 + 부모 알림, 수단 없음 → `False`.
- `tests/test_issuance.py`의 `BatchListTests`: 머리글·숫자 셀·연도 역순, 앞자리 0 복원, 모든 틀린 행 보고(빈 이름·자릿수·범위·연도 형식·중복), 0명·501명, 실제 xlsx를 읽고 파일이 바뀌지 않음. `BatchTemplateTests`: 양식 머리글·텍스트 형식·빈 양식 거부·채운 뒤 읽기, 양식 저장 버튼(저장·열기·취소·잠긴 파일).
- `tests/test_python_launcher.py`: 가드 환경변수·EXE·이미 3.12면 무동작, 찾은 인터프리터로 재실행 후 자식 종료 코드로 종료, 3.12·uv 없으면 안내 후 멈춤, uv로 `.venv` 생성 단계·실패 시 미완성 표시·requirements 변경 감지, `-m` 재실행, 실제 3.14→3.12 재실행, 3.14만 있는 PC 흉내(uv 없음 → 멈춤, `WETAX_UV_E2E=1`이면 uv가 3.12를 받아 `.venv`에서 다시 뜸).
- `tests/test_run_log.py`: 파일에 성명·주소·주민번호 조각·화면 HTML이 남지 않음, 순번·신청번호는 남음, 쓰기 실패 때 한 번만 알리고 발급은 끝까지 감, `logs/`가 Git에서 빠짐.
- `tests/test_ime.py`: 여러 배율에서 IME 글꼴 높이·이름이 Tk 글꼴과 같은지 실제 API로 다시 읽어 확인.
- 추가 테스트도 위택스·2CAPTCHA에 접속하지 않는다. 실제 캡처를 fixture로 넣을 때는 파일 이름을 정답으로 짓는다.
