"""조회 건수 확인 필요: 읽은 행 수가 의심되면 발급은 이어 가되 완료로 세지 않는다(오프라인, 가상 값)."""
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from wetax import batch
from wetax.credentials import CertCredentials, wrap_secret
from wetax.headless import load_app_module

APP = load_app_module()
STATUS = '조회 건수 확인 필요'
RRN = '000000-0000001'


def item(key, year=2025):
    return dict(key=key, year=year, 세목명='재산세', 과세대상='가상시 가상구 가상동 1-2', checked=False)


def make_bot(info_by_year, rows_by_year, log=None):
    """검색 결과와 화면 안내(총 N건·쪽 나눔)만 흉내 낸 진짜 WetaxBot. 제출·출력은 가짜다."""
    bot = APP.WetaxBot(log or Mock(), '')
    bot.page = Mock()
    bot.start = bot.login = bot.ensure_logged_in = bot.close = Mock()
    bot.open_target_search = Mock()
    bot.is_delegate_registered = Mock(return_value=True)

    def search(year):
        rows = [dict(r) for r in rows_by_year.get(year, [])]
        bot.page.evaluate.return_value = dict(dict(keys=[], total=None, paging=False, more=False),
                                               **info_by_year.get(year, {}))
        bot.page.evaluate.side_effect = info_by_year.get(year, {}).get('error')
        bot._log_search_diagnostics(year, rows)
        return rows
    bot.search_year = search
    bot.issue_selected = Mock()
    bot.confirm_submission = Mock(side_effect=lambda name: f'{name}-R')
    bot.print_request = Mock(side_effect=lambda rid, name, label='': Path(f'{rid}.pdf'))
    return bot


def run_gui_batch(bot, people, source):
    app = Mock(spec=APP.App)
    app.bot = bot
    app._ensure_bot.return_value = bot
    app.after.side_effect = lambda _, callback: callback()
    for name in ('_register_batch', '_already_registered', '_submit', '_print_next',
                 '_settle_issue_results', '_finish_batch'):
        getattr(app, name).side_effect = lambda *a, _n=name: getattr(APP.App, _n)(app, *a)
    with patch.object(APP.threading, 'Thread'), patch.object(APP, 'messagebox') as boxes:
        APP.App._batch_worker(app, people, source, 'pw', 1, True, True)
    return boxes


def run_headless(bot, people, select=None):
    creds = CertCredentials(password=wrap_secret('synthetic-pw'), cert_index=1, item_ref='cert', source='vault')
    runner = APP.HeadlessRunner(lambda _: None, select=select)
    with patch.object(APP, 'resolve_cert_credentials', return_value=creds), \
            patch.object(APP, 'open_vault_or_none', return_value=None), \
            patch.object(APP, 'WetaxBot', return_value=bot), patch.object(APP.threading, 'Thread'):
        return runner.run(people)


SUSPICIOUS = [dict(total='1,012'), dict(paging=True, more=True), dict(total='3', paging=True),
              dict(error=RuntimeError('가상 화면 읽기 오류')), dict(total=',')]
FINE = [dict(total='1'), dict(total='1', paging=True), dict(total='1', paging=True, more=True), dict(paging=True)]


@pytest.mark.parametrize('info', SUSPICIOUS)
def test_gui_batch_issues_but_keeps_list_and_does_not_count_as_done(info, tmp_path):
    source = tmp_path / '명단.xlsx'
    source.write_bytes(b'x')
    bot = make_bot({2025: info}, {2025: [item('A')]})
    boxes = run_gui_batch(bot, [batch.Person(2, '가상고객', RRN, [2025])], source)
    bot.issue_selected.assert_called_once()            # 발급은 이어 간다
    bot.print_request.assert_called_once()
    assert source.exists()
    boxes.showinfo.assert_not_called()
    text = boxes.showwarning.call_args.args[1]
    assert f'2행 가상고객: {STATUS}' in text
    assert '완료 0명 / 실패 0명' in text
    assert f'{STATUS} 1명' in text
    assert '중복 신청' in text


@pytest.mark.parametrize('info', SUSPICIOUS)
def test_headless_gives_the_same_status(info):
    bot = make_bot({2025: info}, {2025: [item('A')]})
    result = run_headless(bot, [batch.Person(2, '가상고객', RRN, [2025])])
    assert result['results'][0][2] == STATUS
    assert '중복 신청' in result['results'][0][3]
    assert result['pdfs'] == {'가상고객': [Path('가상고객-R.pdf')]}
    assert result['exit_code'] == 0


def test_only_the_suspicious_person_is_marked(tmp_path):
    """쪽 나눔 로그는 한 번만 남지만 표시는 사람마다 따로 붙고 다음 사람에게 옮지 않는다."""
    people = [batch.Person(2, '가상하나', RRN, [2024]), batch.Person(3, '가상둘', RRN, [2025]),
              batch.Person(4, '가상셋', RRN, [2024])]
    bot = make_bot({2024: dict(paging=True, more=True), 2025: dict(total='1')},
                   {2024: [item('A')], 2025: [item('B')]})
    result = run_headless(bot, people)
    assert [r[2] for r in result['results']] == [STATUS, '완료', STATUS]


def test_zero_rows_with_a_total_is_not_no_issue(tmp_path):
    source = tmp_path / '명단.xlsx'
    source.write_bytes(b'x')
    people = [batch.Person(2, '가상고객', RRN, [2025])]
    boxes = run_gui_batch(make_bot({2025: dict(total='3')}, {}), people, source)
    assert source.exists()
    assert f'가상고객: {STATUS}' in boxes.showwarning.call_args.args[1]
    assert run_headless(make_bot({2025: dict(total='3')}, {}), people)['results'][0][2] == STATUS


def test_select_that_drops_everything_still_reports_the_count_problem():
    bot = make_bot({2025: dict(total='3')}, {2025: [item('A')]})
    result = run_headless(bot, [batch.Person(2, '가상고객', RRN, [2025])], select=lambda _: False)
    assert result['results'][0][2] == STATUS
    bot.issue_selected.assert_not_called()


@pytest.mark.parametrize('info', FINE)
def test_matching_total_or_a_single_page_is_done_and_deletes_the_list(info, tmp_path):
    source = tmp_path / '명단.xlsx'
    source.write_bytes(b'x')
    bot = make_bot({2025: info}, {2025: [item('A')]})
    boxes = run_gui_batch(bot, [batch.Person(2, '가상고객', RRN, [2025])], source)
    assert not source.exists()
    assert '완료 1명' in boxes.showinfo.call_args.args[1]


@pytest.mark.parametrize('info,expected', [
    (dict(total='1', paging=True), ('총 1건', '읽은 행 1건', '쪽 나눔 요소 있음')),
    (dict(), ('총 건수 표시 없음', '읽은 행 1건', '쪽 나눔 요소 없음')),
])
def test_every_search_logs_what_the_screen_showed(info, expected):
    log = Mock()
    make_bot({2025: info}, {2025: [item('A')]}, log).search_year(2025)
    line = next(c.args[0] for c in log.call_args_list if '건수 확인' in c.args[0])
    assert all(part in line for part in expected)


def test_failure_keeps_its_status_and_mentions_the_count_problem():
    bot = make_bot({2025: dict(total='3')}, {2025: [item('A')]})
    bot.print_request.side_effect = RuntimeError('가상 출력 오류')
    row = run_headless(bot, [batch.Person(2, '가상고객', RRN, [2025])])['results'][0]
    assert row[2] == APP.PRINT_CHECK_NEEDED
    assert STATUS in row[3] and '가상고객-R' in row[3]


def test_mismatch_from_a_discarded_retry_is_forgotten():
    bot = make_bot({2024: dict(total='9'), 2025: dict(total='1')}, {2024: [item('A')], 2025: [item('B')]})
    bot.query_tax_items('가상고객', RRN, [2024], None)
    assert APP.count_check_note(bot)
    bot.query_tax_items('가상고객', RRN, [2025], None)
    assert APP.count_check_note(bot) == ''


@pytest.mark.parametrize('info,title', [(dict(total='3'), STATUS), (dict(total='1'), '완료')])
def test_single_run_shows_the_same_status(info, title):
    bot = make_bot({2025: info}, {2025: [item('A')]})
    app = Mock(spec=APP.App)
    app.years = [2025]
    app._ensure_bot.return_value = bot
    app._choose_items.side_effect = lambda items: items
    app._issue.side_effect = lambda *a: None
    app.after.side_effect = lambda _, callback: callback()
    with patch.object(APP.threading, 'Thread'), patch.object(APP, 'messagebox') as boxes:
        APP.App._worker(app, '가상고객', RRN, 'pw', 1, False, True)
    box = boxes.showwarning if title == STATUS else boxes.showinfo
    assert box.call_args.args[0] == title
    assert ('중복 신청' in box.call_args.args[1]) == (title == STATUS)
    boxes.showerror.assert_not_called()
