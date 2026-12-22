# 결정 기록

| 번호 | 결정 | 상태 |
|---|---|---|
| [0001](0001-template-zip-edit.md) | 위임자 서식은 zip 안의 공유 문자열만 바꿔 만든다 | 확정 |
| [0002](0002-captcha-screenshot-chain.md) | CAPTCHA는 화면 캡처 + 여러 풀이 수단 순차 시도 + 사람 입력 폴백 | 확정 |
| [0003](0003-python312-reexec.md) | 다른 버전으로 실행돼도 Python 3.12로 다시 띄운다 | 확정 |
| [0004](0004-single-browser-thread.md) | 브라우저 전용 스레드 하나, 중지해도 브라우저 유지 | 확정 |
| [0005](0005-request-id-baseline.md) | 새 신청은 제출 전후 민원 ID 차이로만 찾는다 | 확정 |
| [0006](0006-retry-query-only.md) | 재시도는 조회 단계만, 등록·제출은 하지 않는다 | 확정 |
| [0007](0007-password-dpapi-only.md) | 인증서 비밀번호는 DPAPI 암호문으로만 저장한다 | 확정 |
| [0008](0008-multi-year-verify-then-split.md) | 여러 연도는 체크 유지를 확인한 뒤 한 번에 신청, 안 되면 연도별 신청 | 확정 |
| [0009](0009-batch-processing.md) | 명단 엑셀 일괄 처리: 전 행 검사, 전원 한 번에 등록, 사람별 전체 발급, 실패해도 계속 | 확정 |
| [0010](0010-registration-precheck.md) | 등록 전에 위택스 위임자 목록을 읽어 이미 등록된 고객은 건너뛴다 | 확정 |
| [0011](0011-search-completion.md) | 과세내역 검색은 고정 대기가 아니라 응답과 표 갱신을 보고 읽는다 | 확정 |
| [0012](0012-submit-first-print-later.md) | 일괄 발급은 신청을 먼저 내고, '완료'를 기다리는 동안 다음 사람을 신청한다 | 확정 |
| [0013](0013-version-in-file-name.md) | 앱 본체 파일 이름에 버전을 붙인다(`지방세_<APP_VERSION>.py`) | 확정 |
| [0014](0014-headless-runner-for-ai.md) | AI 세션은 일괄 실행 코드를 그대로 빌린 HeadlessRunner로 발급한다 | 확정 |
| [0015](0015-batch-identity-and-wait.md) | 중복 고객의 연도를 합치고, 명단 순번으로 PDF를 구분하며, 신청번호 확인부터 대기 시간을 센다 | 설계 확정 |
| [0016](0016-official-print-copy.md) | 공식 인쇄본 한 개를 저장하고, 저장 미확인 건은 신청번호를 남겨 출력만 진행한다 | 설계 확정 |
| [0017](0017-uv-venv-312.md) | 3.14만 있는 PC에서는 uv로 저장소에 3.12 가상환경(.venv)을 만들어 실행한다 | 확정 |
| [0018](0018-count-check-needed.md) | 조회 건수가 의심되면 발급은 이어 가되 `조회 건수 확인 필요`로 표시하고 완료로 세지 않는다 | 확정 |
| [0019](0019-run-log-file.md) | 진행 기록을 성명·과세대상을 가려 날짜별 파일로 남긴다 | 확정 |
