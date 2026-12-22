"""진행 기록 파일: 이름·주소·주민번호를 가리고, 쓰지 못해도 발급을 멈추지 않는다(오프라인, 가상 값)."""
import subprocess
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from wetax import batch
from wetax.headless import load_app_module
from wetax.run_log import RunLog

APP = load_app_module()
ROOT = Path(__file__).resolve().parents[1]
ADDRESS = '가상특별시 가상구 가상동 123-4 가상아파트 101동 1203호'
PERSON = batch.Person(7, '홍가상', '010203-3456789', [2025])


def text_of(folder):
    return ''.join(p.read_text(encoding='utf-8') for p in Path(folder).glob('wetax_*.log'))


@pytest.fixture
def run_log(tmp_path):
    log = RunLog(tmp_path / 'logs')
    log.begin([PERSON])
    log.hide_targets([dict(과세대상=ADDRESS)])
    return log


def test_lines_are_appended_to_a_dated_file(run_log):
    assert run_log.write('첫 줄') is None
    assert run_log.write('둘째 줄') is None
    path = run_log.folder / f'wetax_{datetime.now():%Y%m%d}.log'
    lines = path.read_text(encoding='utf-8').splitlines()
    assert [line.split('] ', 1)[1] for line in lines] == ['첫 줄', '둘째 줄']


@pytest.mark.parametrize('line', [
    '홍가상: 이미 위임 등록됨', '홍 가상 신청', '납세자 홍가상님', r'PDF 저장: C:\out\지방세과세증명서_홍가상_20260101_010101.pdf',
    f'[대화상자] {ADDRESS} 확인', f'조회: 홍가상 | 2025 | 재산세 | {ADDRESS} | 가상구 | 202507',
    '조회: 홍가상 | 2025 | 재산세 | 가상 | 가상구 | 202507',
    '[대화상자] 처음시 처음구 처음동 55-6 처음빌라 2동 301호 입니다',
    '행 찾기 실패: 010203 3456789 0102033456789',
    'Locator.click: strict mode violation: resolved to 2 elements:\n    1) <td>김타인</td> aka x\nCall log:\n  - waiting for 김타인\n',
])
def test_customer_details_never_reach_the_file(run_log, line):
    run_log.write(line)
    text = text_of(run_log.folder)
    assert text
    for secret in ('홍가상', '홍 가상', '123-4', '가상아파트', '55-6', '301호', '010203', '3456789', '김타인', '| 가상 |'):
        assert secret not in text


@pytest.mark.parametrize('line', [
    '홍\n가상 신청번호 202612230000012345', '홍가\r\n  상 신청번호 202612230000012345',
    '가상특별시 가상구\n가상동 123-4 가상아파트\n101동 1203호 홍가상 신청번호 202612230000012345',
    '가상특별시 가상구 가상동 123-4 가상아\n파트 101동 1203호\n홍가상\n신청번호 202612230000012345',
])
def test_details_broken_by_line_breaks_are_hidden_but_ids_stay(run_log, line):
    run_log.write(line)
    text = text_of(run_log.folder)
    for secret in ('홍', '가상', '123-4', '파트', '101동', '1203호'):
        assert secret not in text
    assert '[명단 7번]' in text and '신청번호 202612230000012345' in text


def test_target_that_contains_the_customer_name_is_hidden_whole(run_log):
    run_log.hide_targets([dict(과세대상='홍가상 소유 77-1 별채')])
    run_log.write('[대화상자] 홍가상 소유 77-1 별채 확인')
    assert '77-1' not in text_of(run_log.folder) and '별채' not in text_of(run_log.folder)


def test_row_number_and_request_id_stay_searchable(run_log):
    run_log.write('출력: 홍가상 신청번호 202612230000012345 (PDF 뷰어 열기)')
    run_log.write('7행 홍가상: 완료 - PDF 1개')
    run_log.write('오류: 단계 실패\nCall log:\n  - x\n이미 발급·저장된 PDF: a.pdf')
    text = text_of(run_log.folder)
    assert '[명단 7번] 신청번호 202612230000012345' in text
    assert '7행 [명단 7번]: 완료 - PDF 1개' in text
    assert '이미 발급·저장된 PDF: a.pdf' in text


def test_same_name_twice_shows_both_numbers_and_old_names_stay_hidden(run_log):
    run_log.begin([batch.Person(2, '김가상', '', []), batch.Person(5, '김가상', '', [])])
    run_log.write('김가상 / 홍가상')
    assert '[명단 2·5번] / [고객]' in text_of(run_log.folder)


def test_write_failure_is_reported_once_and_never_raised(tmp_path):
    blocked = tmp_path / 'logs'
    blocked.write_text('폴더가 아니라 파일')
    log = RunLog(blocked)
    assert '진행 기록' in log.write('하나')
    assert log.write('둘') is None


def test_bad_arguments_do_not_raise(run_log):
    run_log.begin(Mock())
    run_log.hide_targets(Mock())


def test_gui_log_writes_the_file(run_log):
    app = Mock()
    app.after.side_effect = lambda _, callback: callback()
    with patch.object(APP, 'RUN_LOG', run_log):
        APP.App.log(app, '홍가상 010203-3456789 발급 시작')
    assert '[명단 7번] *** 발급 시작' in text_of(run_log.folder)
    assert '홍가상 *** 발급 시작' in app.log_box.insert.call_args.args[1]     # 화면은 예전 그대로


def run_headless(run_log, screen):
    from test_count_check import item, make_bot, run_headless as run
    bot = make_bot({}, {2025: [dict(item('A'), 과세대상=ADDRESS)]})
    with patch.object(APP, 'RUN_LOG', run_log):
        original = APP.HeadlessRunner
        with patch.object(APP, 'HeadlessRunner', lambda _, select=None: original(screen, select=select)):
            return run(bot, [PERSON])


def test_headless_run_writes_the_file(tmp_path):
    log, screen = RunLog(tmp_path), []
    result = run_headless(log, screen.append)
    assert result['results'][0][2] == '완료'
    text = text_of(tmp_path)
    assert '7번 [명단 7번]: 완료' in text and '조회: [명단 7번] | 2025 | 재산세 |' in text
    assert '홍가상' not in text and ADDRESS not in text
    assert any(ADDRESS in line for line in screen)


def test_headless_run_finishes_when_the_file_cannot_be_written(tmp_path):
    blocked = tmp_path / 'logs'
    blocked.write_text('x')
    screen = []
    assert run_headless(RunLog(blocked), screen.append)['results'][0][2] == '완료'
    assert sum('진행 기록' in line for line in screen) == 1


def test_logs_folder_is_ignored_by_git():
    done = subprocess.run(['git', 'check-ignore', 'logs/wetax_20260101.log'], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode == 0
    tracked = subprocess.run(['git', 'ls-files', 'logs'], cwd=ROOT, capture_output=True, text=True)
    assert tracked.stdout == ''
