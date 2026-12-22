# 현재 상태

기준일 2026-10-17. 현재 버전 `v1.0`(git 태그 `v1.0`). `py -3.12 -m pytest -q` 결과: 테스트 138개 통과, 하위 테스트 3개 통과, 실패·건너뜀 없음(이 PC에 PaddleOCR·ddddocr·Python 3.12/3.14 모두 설치).

## 완료

| 기능 | 상태 | 근거 |
|---|---|---|
| 공동인증서 자동 로그인(인증서 창 자동 입력, 이미 로그인 시 건너뜀) | 구현, 자동 테스트 없음 | 인증서 창·위택스 실물이 있어야 확인 가능. 실사용으로만 확인됨 |
| 인증서 비밀번호 저장(DPAPI만, 실패 시 저장 안 함, 예전 평문 값 재암호화·삭제) | 구현·테스트 통과 | `PasswordStorageTests` |
| 위임자 등록 서식 생성(A3·B3만 변경, 나머지 원본 그대로, XML 이스케이프) | 구현·테스트 통과 | `DelegateExcelTests` |
| 위임자 등록(업로드·검증·동의·등록) | 구현·테스트 통과(성공 흐름만, 로컬 HTML) | `WetaxFlowTests`. 검증 실패 경로와 등록 뒤 성공 여부 확인은 없음 |
| 임시 위임자 엑셀 삭제(성공·오류·중지 모두), 삭제 실패 경고 | 구현·테스트 통과 | `tests/test_issuance.py` |
| 위임자 선택·발급대상 조회 팝업 열기 | 구현·테스트 통과(로컬 HTML, CAPTCHA 없는 경우) | `WetaxFlowTests`: 템플릿 행·다른 사람 행 대신 맞는 행 선택, 전국 선택, 응답 뒤 늦게 그려진 행도 15초까지 기다려 선택(`test_selection_waits_for_rows_drawn_long_after_the_response`) |
| 조회 3회 재시도(등록·발급은 반복 안 함, 0건·중지·브라우저 닫힘은 재시도 안 함) | 구현·테스트 통과 | `SearchRetryTests` |
| 연도별 조회·항목 수집, 납세번호 기반 식별 | 구현·테스트 통과 | `test_identical_tax_labels_have_distinct_tax_ids` |
| 발급 항목 선택 표(전부 미선택 시작, 체크한 항목만 반환) | 구현·테스트 통과 | `SelectionGuiTests` |
| 연도별 "전체 선택" | 구현·테스트 통과 | `SelectAllGuiTests` |
| 선택 항목만 체크·재확인·제출 | 구현·테스트 통과 | `IssuanceTests`, `test_browser_submission_checks_only_selected_row` |
| 여러 연도 한 번에 신청 + 체크 유지 확인, 유지 안 되면 연도별 신청으로 전환 | 구현·테스트 통과(모의 객체). 위택스가 실제로 어느 쪽으로 동작하는지는 미확인 | `MultiYearIssuanceTests` |
| 제출 전후 민원 ID 대조, 새 신청의 공식 인쇄본 PDF만 저장 | 구현·오프라인 테스트 통과, 실제 위택스 화면 대조 전 | `ApplicationTableTests`, 결정 0016 |
| CAPTCHA 자동 풀이(2CAPTCHA/PaddleOCR/ddddocr) + 사람 입력 폴백 | 구현·테스트 통과 | `tests/test_captcha*.py`, 실측 캡처 6장 중 4장 이상 인식 조건 통과 |
| CAPTCHA 확인 버튼: 입력칸 근처만, 없으면 Enter / 풀이 중 중지 반응 / 2CAPTCHA https | 구현·테스트 통과 | `test_confirm_never_clicks_unrelated_confirm_button_elsewhere_on_page`, `StopDuringSolveTests` |
| Python 3.12 자동 재실행 | 구현·테스트 통과 | `tests/test_python_launcher.py`(3.14→3.12 실측 포함) |
| 중지 후 브라우저 유지·다음 실행 재사용 | 구현·테스트 통과 | `BrowserReuseTests`, `test_stop_keeps_browser_open` |
| 한글 IME 조합 글꼴 동기화 | 구현·테스트 통과 | `tests/test_ime.py` |
| 저장 폴더 열기 버튼 | 구현·테스트 통과 | `OutputFolderTests` |
| 명단 엑셀 일괄 처리(전 행 검사, 전원 일괄 등록 + 실패 시 한 명씩, 사람별 전체 발급, 실패해도 계속, 결과 요약, 전원 성공 시 명단 삭제) | 구현·테스트 통과(모의 객체·로컬 파일) | `BatchListTests`, `MultiRowDelegateExcelTests`, `BatchWorkerTests`. 실제 위택스에서 여러 행 서식 업로드는 미확인 |
| 명단 양식 받기(빈 양식 저장·열기) | 구현·테스트 통과 | `BatchTemplateTests` |
| AI 세션용 화면 없는 일괄 처리 `HeadlessRunner`(일괄 실행 코드 그대로, 신청 먼저·출력 나중, `select`로 항목 고르기, 결과·PDF 경로 반환) | 구현·테스트 통과(모의 객체) | `HeadlessRunnerTests`. 결정 0014 |
| 등록 전 위임자 목록 확인(이미 등록된 고객은 등록 건너뜀, 일괄은 미등록자만 서식에 넣음, 확인 실패 시 예전처럼 등록) | 구현·테스트 통과(모의 객체·로컬 HTML) | `RegistrationPrecheckTests`, `test_is_delegate_registered_only_reads_the_list`, `test_registered_people_are_excluded_from_bulk_form_but_still_issued` |
| 과세내역 검색 완료 판정(응답·표 안정 확인, HTTP 오류·직전 연도 표 그대로면 멈춤, 응답 못 보면 고정 대기) | 구현·테스트 통과(로컬 HTML) | `test_search_waits_for_slow_response_instead_of_reading_an_empty_table`, `test_table_left_unchanged_for_another_year_stops`, `test_no_request_falls_back_to_fixed_wait`, `test_same_rows_redrawn_for_another_year_are_accepted`(같은 행이 새로 그려지면 통과) |
| 일괄 처리 사람별 발급 전 로그인 확인(재로그인 실패면 일괄 중단), 연도 간 중복 납세번호 1건만 유지, 세목 전체 선택 확인 | 구현·테스트 통과 | `SessionAndCollectionTests`, `test_login_is_checked_before_each_person`, `test_failed_relogin_stops_the_batch_instead_of_failing_each_person`, `test_missing_or_unreflected_select_all_stops` |
| 네이티브 충돌 방지(win32ui 메인 스레드 선적재) + 충돌 기록(`logs/crash.log`) | 구현·테스트 통과. 원래 충돌은 재현되지 않아 재발 여부는 실제 실행으로만 확인 가능 | `NativeModulePreloadTests`, `SelectionGuiTests` |

실제 위택스를 상대로 한 끝-끝 자동 검증은 없다(테스트는 오프라인 규칙).

## 남은 일 (우선순위 순)

1. **여러 명 서식 실제 업로드 확인** — 첫 실제 일괄 실행에서 위택스가 여러 행 위임자 서식을 받아 주는지(검증 통과) 로그로 확인한다. "일괄 등록 실패 … 한 명씩 다시 등록합니다"가 뜨면 여러 행 서식이 거부된 것이므로 원인(셀 형식·행 구조)을 조사한다.
2. **첫 실제 여러 연도 발급 때 로그 확인** — "체크가 모두 유지됨"(한 번에 신청)인지 "연도별로 따로 신청"인지 보고, 실무 노트에 확정 사실로 적는다. 유지된다면 PDF에 모든 연도 항목이 들어 있는지도 한 번 본다.
3. **제출 직전 출력 옵션 두 칸(`#txtObrgMarkYn`, `#txtObrgMarkYn2`)의 의미 확인** — 실제 발급 화면에서 라벨을 읽고, 항상 켜는 현재 동작이 업무에 맞는지 세무사가 판단한다.
4. **첫 실제 실행에서 검색 응답 감지 확인** — 로그에 "검색 응답을 감지하지 못해"가 반복되면 위택스 검색 요청 형식이 예상과 다른 것이다. 요청 형식을 보고 판정 조건을 고친다(결정 0011). 진단 로그(행 데이터 항목 이름, 페이지 나누기, "총 N건"과 행 수 차이)도 함께 본다.
5. **이미 등록된 고객이 위임자 목록에 나오는지 확인** — 동의 대기 상태 고객이 목록에 안 나오면 다시 등록하게 된다(결정 0010).
6. **남은 테스트 공백** — 공동인증서 창 자동 입력, 위임자 검증 실패 경로, CAPTCHA가 뜬 상태의 위임자 선택 흐름.

## 막힌 것

없음.

## 2026-12-13 항목 632 검증

- 머리글 없는 첫 사람 연도 오타 누락과 단건 4자리 이외 연도 수용을 수정했다. 기존 오동작 고정 시험은 오류로 전체 중지하는 기대값으로 교체했다.
- 명단·단건 모두 틀린 연도는 금고 확인·작업 시작 전에 거부한다. 네 칸의 명확한 머리글만 생략하며, 숫자·문자 번호와 앞 0·빈 행·역순·차이 10년 및 임의의 4자리 연도 호환을 확인했다.
- 등록만 요청한 결과는 `등록 결과 미확인`, 기존 위임자 목록에서 확인한 경우만 `완료`다. 미확인 명단은 보존한다. 화면 없는 실행도 같은 상태를 반환하고 종료코드 0의 의미는 바꾸지 않았다.
- 기존 전체 오프라인 시험: 313 통과, 1 건너뜀, 하위 시험 29 통과. 모든 기존 파일을 포함했고 외부 연결 시도는 0이었다. 경고 2건은 기존 OCR 의존 패키지 안내다. 전체 출력에 건너뜀 사유는 기록되지 않아 이 기록에서는 추정하지 않는다.
- 전체 검사 후 CLI `--no-issue` 결과 전달 회귀 시험을 추가하여 창 없는 입력·결과 시험 49건 통과를 확인했다. 실제 Tk 비표시 창 하나에서도 4자리·짧은 연도·빈칸·역순·범위와 외부 실행 전 정지 및 등록 안내를 확인하고 닫았다.
- 실제 위택스·인증서·고객정보·외부 CAPTCHA는 사용하지 않았다. 등록 성공 문구·동의 상태·출력 옵션·신청내역 화면 정렬 등은 오프라인에서 미확인이다. 외부 처리·대기·재시도·보안·CAPTCHA 코드는 변경하지 않았다.

## 2026-12-13 항목 632 연도 후속 (창 없는 검사만)

- 이전 0000 허용 시험은 정수 변환 뒤 0이 되어 네 자리 연도를 보존하지 못하는 잘못된 기준이었다. 정상 경계는 1000/9999로 고치고 0202·0000·0999를 단건과 명단 양쪽에서 거부한다.
- 외부 조회 코드를 바꾸지 않고 입력과 정수 변환 뒤 자릿수만 검사한다. 0으로 시작하는 값은 원인을 알 수 있는 안내를 표시한다. 정상 숫자 셀·양끝 공백·역순·차이 10년/11년·주민번호 앞 0 처리를 보존한다.
- `tests/test_year_final.py`의 창 없는 4개 시험 묶음에서 수정 전 실패 27건, 수정 후 실패·오류 0건을 확인했다. 명단 첫째·다음 사람과 두 칸 각각/양쪽의 오류, 금고 모의 함수·작업·설정 저장 전 정지 및 기존 메모리 설정 보존을 확인했다.
- `py -3.12 -m unittest discover -s tests -p test_year_final.py -v`로 실행한다. 앱 전체·Tk·브라우저·금고 모듈·pytest conftest를 불러오지 않는다. 이번 변경 후 전체시험·실제 비표시 창 시험은 실행하지 않았으며 다음 별도 단독 차례에 재개해야 한다. 위의 전체시험 결과는 이전 커밋에 대한 기록이다.
- 2026-12-18 후속 확인: 위 두 커밋을 origin/main과 합친 상태에서 `.venv\Scripts\python.exe -m pytest -q`(3.12.16) 전체 오프라인 시험 329 통과, 2 건너뜀, 하위 시험 64 통과.

## 2026-12-23 조회 건수 확인·진행 기록 파일 (v1.4)

- 읽은 행 수가 조회 팝업의 "총 N건"과 다르거나, "총 N건"이 없는데 2쪽 이상·다음 쪽이 있거나, 건수를 읽지 못하면 발급은 이어 가되 `조회 건수 확인 필요`로 표시하고 명단을 남긴다(결정 0018). 수정 전 코드에서 `tests/test_count_check.py` 12건 실패, 수정 후 통과.
- 진행 줄을 성명·과세대상을 가려 `logs/wetax_<YYYYMMDD>.log`에 남긴다(결정 0019, `tests/test_run_log.py`).
- 전체 오프라인 시험(3.12.16): 376 통과, 3 건너뜀(uv 새 설치 2건, 금고 통합 1건), 하위 시험 81 통과. 금고 통합 시험은 금고 코드 위치를 지정해 따로 돌려 통과.
- 실제 위택스에서 "총 N건" 문구와 쪽 나눔 요소가 어떻게 나오는지는 미확인이다(`findings.md`).
