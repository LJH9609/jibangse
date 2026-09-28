# 현재 상태

기준일 2026-09-29. `py -3.12 -m pytest -q` 결과: 테스트 96개 통과, 하위 테스트 3개 통과, 실패·건너뜀 없음(이 PC에 PaddleOCR·ddddocr·Python 3.12/3.14 모두 설치).

## 완료

| 기능 | 상태 | 근거 |
|---|---|---|
| 공동인증서 자동 로그인(인증서 창 자동 입력, 이미 로그인 시 건너뜀) | 구현, 자동 테스트 없음 | 인증서 창·위택스 실물이 있어야 확인 가능. 실사용으로만 확인됨 |
| 인증서 비밀번호 저장(DPAPI만, 실패 시 저장 안 함, 예전 평문 값 재암호화·삭제) | 구현·테스트 통과 | `PasswordStorageTests` |
| 위임자 등록 서식 생성(A3·B3만 변경, 나머지 원본 그대로, XML 이스케이프) | 구현·테스트 통과 | `DelegateExcelTests` |
| 위임자 등록(업로드·검증·동의·등록) | 구현·테스트 통과(성공 흐름만, 로컬 HTML) | `WetaxFlowTests`. 검증 실패 경로와 등록 뒤 성공 여부 확인은 없음 |
| 임시 위임자 엑셀 삭제(성공·오류·중지 모두), 삭제 실패 경고 | 구현·테스트 통과 | `tests/test_issuance.py` |
| 위임자 선택·발급대상 조회 팝업 열기 | 구현·테스트 통과(로컬 HTML, CAPTCHA 없는 경우) | `WetaxFlowTests`: 템플릿 행·다른 사람 행 대신 맞는 행 선택, 전국 선택 |
| 조회 3회 재시도(등록·발급은 반복 안 함, 0건·중지·브라우저 닫힘은 재시도 안 함) | 구현·테스트 통과 | `SearchRetryTests` |
| 연도별 조회·항목 수집, 납세번호 기반 식별 | 구현·테스트 통과 | `test_identical_tax_labels_have_distinct_tax_ids` |
| 발급 항목 선택 표(전부 미선택 시작, 체크한 항목만 반환) | 구현·테스트 통과 | `SelectionGuiTests` |
| 연도별 "전체 선택" | 구현·테스트 통과 | `SelectAllGuiTests` |
| 선택 항목만 체크·재확인·제출 | 구현·테스트 통과 | `IssuanceTests`, `test_browser_submission_checks_only_selected_row` |
| 여러 연도 한 번에 신청 + 체크 유지 확인, 유지 안 되면 연도별 신청으로 전환 | 구현·테스트 통과(모의 객체). 위택스가 실제로 어느 쪽으로 동작하는지는 미확인 | `MultiYearIssuanceTests` |
| 제출 전후 민원 ID 대조, 새 신청 PDF만 저장 | 구현·테스트 통과 | `ApplicationTableTests`, `test_pdf_download_uses_new_request_popup` |
| CAPTCHA 자동 풀이(2CAPTCHA/PaddleOCR/ddddocr) + 사람 입력 폴백 | 구현·테스트 통과 | `tests/test_captcha*.py`, 실측 캡처 6장 중 4장 이상 인식 조건 통과 |
| CAPTCHA 확인 버튼: 입력칸 근처만, 없으면 Enter / 풀이 중 중지 반응 / 2CAPTCHA https | 구현·테스트 통과 | `test_confirm_never_clicks_unrelated_confirm_button_elsewhere_on_page`, `StopDuringSolveTests` |
| Python 3.12 자동 재실행 | 구현·테스트 통과 | `tests/test_python_launcher.py`(3.14→3.12 실측 포함) |
| 중지 후 브라우저 유지·다음 실행 재사용 | 구현·테스트 통과 | `BrowserReuseTests`, `test_stop_keeps_browser_open` |
| 한글 IME 조합 글꼴 동기화 | 구현·테스트 통과 | `tests/test_ime.py` |
| 저장 폴더 열기 버튼 | 구현·테스트 통과 | `OutputFolderTests` |

실제 위택스를 상대로 한 끝-끝 자동 검증은 없다(테스트는 오프라인 규칙).

## 남은 일 (우선순위 순)

1. **여러 고객 일괄 처리** — 엑셀 파일에 `이름 · 주민등록번호 · 발급연도`를 적어 올리면, 목록의 고객마다 위임자 등록과 해당 연도 과세내역 전체 발급을 처리한다. 이 모드에서는 "업로드한 목록 = 사용자가 지정한 발급 대상"이 되고, 화면 체크를 거치지 않는다. 이미 확정된 발급 안전 규칙(재확인, 기준선, 제출 1회, 새 신청 PDF만 저장)은 고객마다 그대로 적용한다. 정해야 할 것: 입력 엑셀 양식(연도 칸이 한 연도인지 범위인지), 한 고객 실패 시 다음 고객으로 넘어갈지, 위임자 등록을 위택스 서식 한 파일(최대 500명)로 묶을지 고객별로 할지, 결과 요약 보고 방식, 이름·주민번호가 든 입력 엑셀을 어디에 두고 언제 지울지.
2. **첫 실제 여러 연도 발급 때 로그 확인** — "체크가 모두 유지됨"(한 번에 신청)인지 "연도별로 따로 신청"인지 보고, 실무 노트에 확정 사실로 적는다. 유지된다면 PDF에 모든 연도 항목이 들어 있는지도 한 번 본다.
3. **제출 직전 출력 옵션 두 칸(`#txtObrgMarkYn`, `#txtObrgMarkYn2`)의 의미 확인** — 실제 발급 화면에서 라벨을 읽고, 항상 켜는 현재 동작이 업무에 맞는지 세무사가 판단한다.
4. **남은 테스트 공백** — 공동인증서 창 자동 입력, 위임자 검증 실패 경로, CAPTCHA가 뜬 상태의 위임자 선택 흐름.

## 막힌 것

없음.
