"""Offline regressions: never connect to Wetax or use real taxpayer data."""
import base64
import html
import importlib.util
import json
import sys
import threading
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch


SOURCE = next(Path(__file__).resolve().parents[1].glob('지방세_v*.py'))
SPEC = importlib.util.spec_from_file_location('wetax_under_test', SOURCE)
APP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(APP)
from wetax import batch as APP_BATCH  # noqa: E402


def dispose_app(root):
    """Tk 창을 없애고 순환 참조(App <-> Tk 변수)를 메인 스레드에서 바로 수거한다."""
    import gc
    try:
        root.destroy()
    finally:
        gc.collect()


_SHARED = {}


def shared_app():
    """GUI 테스트가 함께 쓰는 App 하나. Tk 인터프리터를 한 프로세스에서 여러 번
    만들었다 없애면 스레드를 쓰는 GUI 테스트 뒤에 Tk 생성이 가끔 실패해서, 창은 한 번만 만든다."""
    if 'app' not in _SHARED:
        with patch.object(APP, 'load_config', return_value={}), \
                patch.object(APP, 'open_vault_or_none', return_value=None), \
                patch.object(APP, 'preload_native_modules') as preload:
            root = APP.App()
        root.withdraw()
        root.log = Mock()
        _SHARED['app'] = root
        _SHARED['preload_calls'] = preload.call_count
    root = _SHARED['app']
    root.stop_event.clear()
    return root


def tearDownModule():
    if 'app' in _SHARED:
        dispose_app(_SHARED.pop('app'))


def start_tcl_thread(target):
    """Tcl 을 건드리는 테스트 스레드를 시작하고, OS 스레드 핸들을 함께 돌려준다."""
    import ctypes
    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    handle = ctypes.windll.kernel32.OpenThread(0x00100000, False, thread.native_id)  # SYNCHRONIZE
    return thread, handle


def join_tcl_thread(thread, handle, timeout=5):
    """Python join 뒤에도 OS 스레드 종료(Tcl 스레드 정리 포함)까지 기다린다."""
    import ctypes
    thread.join(timeout)
    if handle:
        ctypes.windll.kernel32.WaitForSingleObject(handle, int(timeout * 1000))
        ctypes.windll.kernel32.CloseHandle(handle)


class OutputFolderTests(unittest.TestCase):
    def test_button_creates_and_opens_output_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / '결과 폴더'
            with patch.object(APP, 'OUT_DIR', folder), patch.object(APP.os, 'startfile') as open_folder:
                APP.App.on_open_output(Mock())
                self.assertTrue(folder.is_dir())
                open_folder.assert_called_once_with(str(folder))

    def test_open_failure_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(APP, 'OUT_DIR', Path(tmp)), patch.object(
                APP.os, 'startfile', side_effect=OSError('unavailable')
            ), patch.object(APP.messagebox, 'showerror') as error:
                APP.App.on_open_output(Mock())
                error.assert_called_once()
                self.assertIn('unavailable', error.call_args.args[1])


def app_mock():
    """App 메서드를 직접 부를 때 내부 도우미는 실제 구현을 쓰는 Mock."""
    app = Mock()
    app._delete_temp_excel.side_effect = lambda x: APP.App._delete_temp_excel(app, x)
    for helper in ('_submit', '_print_submitted', '_log_unprinted', '_print_next',
                   '_settle_issue_results'):
        getattr(app, helper).side_effect = (
            lambda *a, _f=getattr(APP.App, helper): _f(app, *a))
    app._register_with_temporary_excel.side_effect = (
        lambda *a: APP.App._register_with_temporary_excel(app, *a))
    return app


class VersionFileNameTests(unittest.TestCase):
    def test_file_name_matches_app_version(self):
        # 버전을 올리면 파일 이름도 같이 바꾼다(결정 0013). 루트의 .py는 앱 본체와 공용 vault_link.py뿐이어야 한다.
        app_py = sorted(p.name for p in SOURCE.parent.glob('지방세_v*.py'))
        self.assertEqual(app_py, [f'지방세_{APP.APP_VERSION}.py'])
        root_py = sorted(p.name for p in SOURCE.parent.glob('*.py'))
        self.assertEqual(root_py, sorted(['vault_link.py', f'지방세_{APP.APP_VERSION}.py']))


class TemporaryExcelTests(unittest.TestCase):
    def test_delete_failure_warns_without_hiding_registration_error(self):
        app = app_mock()
        app.after.side_effect = lambda delay, callback: callback()
        bot = Mock()
        bot.register_delegate.side_effect = RuntimeError('registration failed')
        xlsx = Mock()
        xlsx.unlink.side_effect = PermissionError('locked')
        with patch.object(APP, 'make_delegate_excel', return_value=xlsx), patch.object(
            APP.messagebox, 'showwarning'
        ) as warning:
            with self.assertRaisesRegex(RuntimeError, 'registration failed'):
                APP.App._register_with_temporary_excel(app, bot, '테스트', '')
            warning.assert_called_once()

    def test_issue_only_does_not_create_excel(self):
        app = Mock()
        app.do_delegate_var.get.return_value = False
        app.do_issue_var.get.return_value = False
        with patch.object(APP, 'WetaxBot') as bot_type, patch.object(APP, 'make_delegate_excel') as make:
            bot_type.return_value.ctx.pages = []
            APP.App._worker(app, '테스트', '', '', 1, False, False)
            make.assert_not_called()
            app._register_with_temporary_excel.assert_not_called()

    def test_generated_excel_removed_on_success_error_and_stop(self):
        for failure in (None, RuntimeError('upload failed'), APP.StopRequested()):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as tmp:
                xlsx = Path(tmp) / '위임자등록_테스트.xlsx'
                xlsx.write_bytes(b'temporary personal data')
                pdf = Path(tmp) / 'result.pdf'
                pdf.write_bytes(b'keep')
                bot = Mock()
                def register(path):
                    self.assertTrue(path.exists())
                    if failure:
                        raise failure
                bot.register_delegate.side_effect = register
                with patch.object(APP, 'make_delegate_excel', return_value=xlsx):
                    if failure:
                        with self.assertRaises(type(failure)):
                            APP.App._register_with_temporary_excel(app_mock(), bot, '테스트', '')
                    else:
                        APP.App._register_with_temporary_excel(app_mock(), bot, '테스트', '')
                self.assertFalse(xlsx.exists())
                self.assertEqual(pdf.read_bytes(), b'keep')


class SearchRetryTests(unittest.TestCase):
    def setUp(self):
        self.bot = APP.WetaxBot(Mock(), '', stop_event=threading.Event())
        self.bot.page = Mock()
        self.bot.page.is_closed.return_value = False
        self.bot.open_target_search = Mock()
        self.bot.collect_tax_items = Mock(return_value=[{'key': 'A'}])
        self.wait_captcha = Mock()

    def search(self):
        return self.bot.query_tax_items('테스트', '000000-0000000', [2025], self.wait_captcha)

    def test_reopens_search_after_temporary_open_failure(self):
        self.bot.open_target_search.side_effect = [RuntimeError('temporary'), None]
        self.assertEqual(self.search(), [{'key': 'A'}])
        self.assertEqual(self.bot.open_target_search.call_count, 2)
        self.bot.collect_tax_items.assert_called_once_with([2025])

    def test_discards_partial_collection_and_reopens(self):
        self.bot.collect_tax_items.side_effect = [RuntimeError('temporary'), [{'key': 'B'}]]
        self.assertEqual(self.search(), [{'key': 'B'}])
        self.assertEqual(self.bot.open_target_search.call_count, 2)

    def test_persistent_failure_is_bounded(self):
        self.bot.open_target_search.side_effect = RuntimeError('temporary')
        with self.assertRaisesRegex(RuntimeError, 'temporary'):
            self.search()
        self.assertEqual(self.bot.open_target_search.call_count, 3)

    def test_stop_and_closed_browser_are_not_retried(self):
        self.bot.open_target_search.side_effect = APP.StopRequested()
        with self.assertRaises(APP.StopRequested):
            self.search()
        self.assertEqual(self.bot.open_target_search.call_count, 1)
        self.bot.open_target_search.reset_mock()
        self.bot.open_target_search.side_effect = RuntimeError('closed')
        self.bot.page.is_closed.return_value = True
        with self.assertRaisesRegex(RuntimeError, 'closed'):
            self.search()
        self.assertEqual(self.bot.open_target_search.call_count, 1)

    def test_stop_during_retry_delay(self):
        self.bot.open_target_search.side_effect = RuntimeError('temporary')
        self.bot.page.wait_for_timeout.side_effect = lambda _: self.bot.stop_event.set()
        with self.assertRaises(APP.StopRequested):
            self.search()
        self.assertEqual(self.bot.open_target_search.call_count, 1)

    def test_empty_results_are_returned_without_retry(self):
        self.bot.collect_tax_items.return_value = []
        self.assertEqual(self.search(), [])
        self.bot.open_target_search.assert_called_once()

    def test_worker_retries_query_without_repeating_registration_or_issuance(self):
        app = app_mock()
        app.years = [2025]
        app.stop_event = self.bot.stop_event
        app._choose_items.return_value = [{'key': 'A'}]
        self.bot.start = Mock()
        self.bot.login = Mock()
        self.bot.close = Mock()
        self.bot.issue_selected = Mock()
        self.bot.confirm_submission = Mock(return_value='new')
        self.bot.print_request = Mock(return_value=None)
        self.bot.ctx = Mock(pages=[])
        self.bot.open_target_search.side_effect = [RuntimeError('temporary'), None]
        app._ensure_bot.return_value = self.bot
        app._already_registered.return_value = False
        app._issue.side_effect = lambda *args: APP.App._issue(app, *args)
        with patch.object(APP.threading, 'Thread'):
            APP.App._worker(app, '테스트', '000000-0000000', '', 1, True, True)
        app._register_with_temporary_excel.assert_called_once()
        self.assertEqual(self.bot.open_target_search.call_count, 2)
        self.bot.issue_selected.assert_called_once_with([{'key': 'A'}])

    def test_stop_keeps_browser_open(self):
        app = Mock()
        app.years = [2025]
        app.do_delegate_var.get.return_value = False
        app._ensure_bot.return_value = self.bot
        app._choose_items.return_value = []
        self.bot.login = Mock()
        self.bot.close = Mock()
        self.bot.query_tax_items = Mock(return_value=[{'key': 'A'}])
        with patch.object(APP.threading, 'Thread'):
            APP.App._worker(app, '테스트', '000000-0000000', '', 1, False, True)
        self.bot.close.assert_not_called()


class BrowserReuseTests(unittest.TestCase):
    def test_live_browser_is_reused_with_new_credentials(self):
        app = Mock()
        old = Mock()
        old.is_alive.return_value = True
        app.bot = old
        with patch.object(APP, 'WetaxBot') as new_bot:
            bot = APP.App._ensure_bot(app, 'new-pw', 3)
        self.assertIs(bot, old)
        new_bot.assert_not_called()
        self.assertEqual(old.cert_index, 3)
        self.assertTrue(old.cert_password.matches('new-pw'))
        self.assertEqual(str(old.cert_password), '***')

    def test_closed_browser_is_replaced(self):
        app = Mock()
        app.bot = Mock()
        app.bot.is_alive.return_value = False
        with patch.object(APP, 'WetaxBot') as new_bot:
            bot = APP.App._ensure_bot(app, 'pw', 1)
        app._close_bot.assert_called_once()
        new_bot.return_value.start.assert_called_once()
        self.assertIs(bot, new_bot.return_value)


class IssuanceTests(unittest.TestCase):
    def setUp(self):
        self.bot = APP.WetaxBot(Mock(), '', stop_event=threading.Event())
        self.bot.page = Mock()
        self.bot.ctx = Mock()
        self.bot.search_year = Mock(return_value=[
            dict(key='A', idx=0, checked=False),
            dict(key='B', idx=1, checked=True),
        ])
        self.bot._read_search_rows = Mock(return_value=[
            dict(key='A', idx=0, checked=True),
            dict(key='B', idx=1, checked=False),
        ])
        self.bot._read_application_rows = Mock(return_value=[
            dict(request_id='old', cells=['old', 'Test User'])])
        self.selected = [dict(year=2025, key='A')]

    def assert_not_submitted(self):
        self.assertNotIn('#btnTxtCtfdIssu',
                         [c.args[0] for c in self.bot.page.click.call_args_list])

    def test_exact_selection_submits_after_verification(self):
        self.bot.issue_selected(self.selected)
        self.assertEqual([c.args[1] for c in self.bot.page.evaluate.call_args_list
                          if len(c.args) == 2], [0, 1])
        self.assertEqual(self.bot.application_ids_before, {'old'})
        self.bot.page.click.assert_any_call('#btnTxtCtfdIssu')
        self.bot.ctx.new_page.return_value.close.assert_called_once()

    def test_missing_selection_stops(self):
        self.bot.search_year.return_value = []
        with self.assertRaises(RuntimeError):
            self.bot.issue_selected(self.selected)
        self.assert_not_submitted()

    def test_duplicate_display_rows_stop(self):
        self.bot.search_year.return_value = [
            dict(key='A', idx=i, checked=False) for i in range(2)]
        with self.assertRaises(RuntimeError):
            self.bot.issue_selected(self.selected)
        self.bot.page.evaluate.assert_not_called()
        self.assert_not_submitted()

    def test_duplicate_user_selection_stops(self):
        with self.assertRaises(RuntimeError):
            self.bot.issue_selected(self.selected * 2)
        self.assert_not_submitted()

    def test_empty_selection_stops(self):
        with self.assertRaises(RuntimeError):
            self.bot.issue_selected([])
        self.assert_not_submitted()

    def test_failed_checkbox_update_stops(self):
        self.bot._read_search_rows.return_value = [dict(key='A', idx=0, checked=False)]
        with self.assertRaises(RuntimeError):
            self.bot.issue_selected(self.selected)
        self.assert_not_submitted()

    def test_failed_history_read_stops_and_closes_page(self):
        self.bot._read_application_rows.side_effect = RuntimeError('unknown layout')
        with self.assertRaises(RuntimeError):
            self.bot.issue_selected(self.selected)
        self.assert_not_submitted()
        self.bot.ctx.new_page.return_value.close.assert_called_once()

    def test_cancel_stops_submission(self):
        self.bot.stop_event.set()
        with self.assertRaises(APP.StopRequested):
            self.bot.issue_selected(self.selected)
        self.assert_not_submitted()

    def test_only_new_request_can_be_printed(self):
        self.bot.application_ids_before = {'old'}
        self.bot._read_application_rows.return_value = [
            dict(request_id='old', cells=['old', 'Test User']),
            dict(request_id='new', cells=['new', 'Test User']),
        ]
        self.bot.page.locator.return_value.filter.return_value.count.return_value = 1
        self.bot._find_submitted_row('Test User')
        self.assertEqual(self.bot.submitted_request_id, 'new')

    def test_old_request_only_never_prints(self):
        self.bot.application_ids_before = {'old'}
        with self.assertRaises(RuntimeError):
            self.bot._find_submitted_row('Test User')
        self.assertIsNone(self.bot.submitted_request_id)

    def test_ambiguous_new_requests_stop(self):
        self.bot.application_ids_before = {'old'}
        self.bot._read_application_rows.return_value = [
            dict(request_id=i, cells=[i, 'Test User']) for i in ['new1', 'new2']]
        with self.assertRaises(RuntimeError):
            self.bot._find_submitted_row('Test User')

    def test_missing_baseline_stops(self):
        with self.assertRaises(RuntimeError):
            self.bot._find_submitted_row('Test User')


class MultiYearIssuanceTests(unittest.TestCase):
    """여러 연도를 한 번에 신청하되 위택스가 앞 연도 체크를 잃으면 제출하지 않는다."""

    def setUp(self):
        self.bot = APP.WetaxBot(Mock(), '', stop_event=threading.Event())
        self.bot.page = Mock()
        self.bot.ctx = Mock()
        self.initial = [dict(key='A', idx=0, checked=False)]
        self.checked = [dict(key='A', idx=0, checked=True)]
        self.bot._read_search_rows = Mock(return_value=self.checked)
        self.bot._read_application_rows = Mock(return_value=[
            dict(request_id='old', cells=['old', 'Test User'])])
        self.selected = [dict(year=2024, key='A'), dict(year=2025, key='A')]

    def submitted(self):
        return '#btnTxtCtfdIssu' in [c.args[0] for c in self.bot.page.click.call_args_list]

    def test_retained_selection_submits_once(self):
        # 첫 검색은 체크 전, 재확인 검색에서는 앞서 한 체크가 그대로 보인다.
        self.bot.search_year = Mock(side_effect=[self.initial, self.initial,
                                                 self.checked, self.checked])
        self.bot.issue_selected(self.selected)
        self.assertEqual([c.args[0] for c in self.bot.search_year.call_args_list],
                         [2024, 2025, 2024, 2025])
        self.assertEqual([c.args[0] for c in self.bot.page.click.call_args_list].count(
            '#btnTxtCtfdIssu'), 1)

    def test_lost_selection_is_never_submitted(self):
        self.bot.search_year = Mock(side_effect=[self.initial, self.initial,
                                                 self.initial, self.checked])
        with self.assertRaises(APP.SelectionNotRetained):
            self.bot.issue_selected(self.selected)
        self.assertFalse(self.submitted())
        self.bot.ctx.new_page.assert_not_called()

    def test_single_year_skips_retention_check(self):
        self.bot.search_year = Mock(return_value=self.initial)
        self.bot.issue_selected(self.selected[:1])
        self.assertEqual(self.bot.search_year.call_count, 1)
        self.assertTrue(self.submitted())

    def test_retained_path_prints_one_pdf(self):
        app, bot, pdfs = app_mock(), Mock(), []
        bot.confirm_submission.return_value = 'r1'
        bot.print_request.return_value = Path('one.pdf')
        APP.App._issue(app, bot, 'Test User', '000000-0000000', self.selected, pdfs)
        bot.issue_selected.assert_called_once_with(self.selected)
        bot.reopen_target_search.assert_not_called()
        bot.print_request.assert_called_once_with('r1', 'Test User', '')
        self.assertEqual(pdfs, [Path('one.pdf')])

    def test_fallback_submits_every_year_before_printing(self):
        # 연도별 신청은 모두 먼저 내고(신청번호는 제출 직후 확정), 출력은 낸 순서대로 한다.
        app, bot, pdfs, order = app_mock(), Mock(), [], []
        bot.issue_selected.side_effect = [APP.SelectionNotRetained('lost'), None, None]
        ids = iter(['r2024', 'r2025'])
        bot.confirm_submission.side_effect = lambda name: order.append('confirm') or next(ids)
        bot.print_request.side_effect = (
            lambda rid, name, label='': order.append('print') or Path(f'{label}.pdf'))
        APP.App._issue(app, bot, 'Test User', '000000-0000000', self.selected, pdfs)
        self.assertEqual(bot.reopen_target_search.call_count, 2)
        self.assertEqual([c.args[0] for c in bot.issue_selected.call_args_list[1:]],
                         [[self.selected[0]], [self.selected[1]]])
        self.assertEqual(order, ['confirm', 'confirm', 'print', 'print'])
        self.assertEqual([c.args[:3] for c in bot.print_request.call_args_list],
                         [('r2024', 'Test User', '2024년'), ('r2025', 'Test User', '2025년')])
        self.assertEqual(pdfs, [Path('2024년.pdf'), Path('2025년.pdf')])

    def test_failed_second_submission_still_prints_the_first(self):
        app, bot, pdfs = app_mock(), Mock(), []
        bot.issue_selected.side_effect = [APP.SelectionNotRetained('lost'), None,
                                          RuntimeError('2025 failed')]
        bot.confirm_submission.return_value = 'r2024'
        bot.print_request.return_value = Path('2024년.pdf')
        with self.assertRaisesRegex(RuntimeError, '2025 failed'):
            APP.App._issue(app, bot, 'Test User', '000000-0000000', self.selected, pdfs)
        bot.print_request.assert_called_once_with('r2024', 'Test User', '2024년')
        self.assertEqual(pdfs, [Path('2024년.pdf')])

    def test_stop_before_printing_names_unprinted_requests(self):
        app, bot, pdfs = app_mock(), Mock(), []
        bot.confirm_submission.return_value = 'r1'
        bot.print_request.side_effect = APP.StopRequested()
        with self.assertRaises(APP.StopRequested):
            APP.App._issue(app, bot, 'Test User', '000000-0000000', self.selected, pdfs)
        self.assertIn('r1', app.log.call_args.args[0])
        self.assertIn('재신청하지 말고', app.log.call_args.args[0])

    def test_partial_fallback_failure_reports_saved_pdfs(self):
        app = Mock()
        app.years = [2024, 2025]
        app.do_delegate_var.get.return_value = False
        app._choose_items.return_value = self.selected
        bot = Mock()
        bot.query_tax_items.return_value = self.selected
        app._ensure_bot.return_value = bot

        def issue(bot_, name, rrn, selected, pdfs):
            pdfs.append(Path('2024년.pdf'))
            raise RuntimeError('2025 failed')

        app._issue.side_effect = issue
        app.after.side_effect = lambda delay, callback: callback()
        with patch.object(APP.threading, 'Thread'), patch.object(APP.messagebox, 'showerror') as error:
            APP.App._worker(app, 'Test User', '000000-0000000', '', 1, False, True)
        message = error.call_args.args[1]
        self.assertIn('2025 failed', message)
        self.assertIn('2024년.pdf', message)


class ApplicationTableTests(unittest.TestCase):
    """Exercise the actual JavaScript and locators on local HTML only."""
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch(headless=True, channel='chrome')
        except Exception:
            try:
                cls.browser = cls.playwright.chromium.launch(headless=True)
            except Exception:
                cls.playwright.stop()
                raise

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.context = self.browser.new_context()
        self.page = self.context.new_page()
        self.bot = APP.WetaxBot(Mock(), '')
        self.bot.page = self.page

    def tearDown(self):
        self.context.close()

    def table(self, body, header='신청번호'):
        self.page.set_content(
            f'<table><thead><tr><th>{header}</th><th>납세자</th></tr></thead>'
            f'<tbody>{body}</tbody></table>')

    def test_parse_and_locate_new_request_after_reorder(self):
        self.table('<tr><td>old</td><td>Test User</td></tr>')
        self.bot.application_ids_before = {
            r['request_id'] for r in self.bot._read_application_rows(self.page)}
        self.table('<tr><td>new</td><td>Test User</td></tr>'
                   '<tr><td>old</td><td>Test User</td></tr>')
        row = self.bot._find_submitted_row('Test User')
        self.page.evaluate("""() => {
            const body = document.querySelector('tbody');
            body.appendChild(body.firstElementChild);
        }""")
        self.assertEqual(row.locator('td').first.inner_text(), 'new')

    def test_explicit_empty_history_is_valid(self):
        self.table('<tr><td colspan="2">조회된 내역이 없습니다.</td></tr>')
        self.assertEqual(self.bot._read_application_rows(self.page), [])

    def test_loading_table_is_not_empty_history(self):
        self.table('')
        with self.assertRaises(RuntimeError):
            self.bot._read_application_rows(self.page)

    def test_unrecognized_header_stops(self):
        self.table('<tr><td>old</td><td>Test User</td></tr>', header='순번')
        with self.assertRaises(RuntimeError):
            self.bot._read_application_rows(self.page)

    def test_duplicate_request_ids_stop(self):
        self.table('<tr><td>old</td><td>Test User</td></tr>' * 2)
        with self.assertRaises(RuntimeError):
            self.bot._read_application_rows(self.page)

    def test_missing_request_id_stops(self):
        self.table('<tr><td>-</td><td>Test User</td></tr>')
        with self.assertRaises(RuntimeError):
            self.bot._read_application_rows(self.page)

    def wetax_table(self, ids):
        # Reproduce the observed cfGrid rowData interface using synthetic records only.
        self.page.set_content('''<table id="tblListIssuDtcnInq">
            <thead><tr><th>발급일</th><th>납세자명</th><th>출력</th></tr></thead>
            <tbody></tbody></table>''')
        self.page.evaluate('''ids => {
            window.jQuery = row => ({data: key => row.fixtureData});
            for (const id of ids) {
                const row = document.querySelector('tbody').insertRow();
                row.innerHTML = '<td>2026-09-05</td><td>Test User</td><td>출력</td>';
                row.fixtureData = {cvlcptId:id};
            }
        }''', ids)

    def test_real_site_shape_reads_hidden_civil_id(self):
        self.wetax_table(['old', 'new'])
        self.assertEqual([r['request_id'] for r in self.bot._read_application_rows(self.page)],
                         ['old', 'new'])
        self.bot.application_ids_before = {'old'}
        row = self.bot._find_submitted_row('Test User')
        self.assertEqual(row.get_attribute('data-wetax-verified-request-id'), 'new')

    def test_real_site_shape_rejects_missing_civil_id(self):
        self.wetax_table([''])
        with self.assertRaises(RuntimeError):
            self.bot._read_application_rows(self.page)

    def test_real_site_shape_rejects_duplicate_civil_id(self):
        self.wetax_table(['same', 'same'])
        with self.assertRaises(RuntimeError):
            self.bot._read_application_rows(self.page)

    def test_real_site_empty_message(self):
        self.wetax_table([])
        self.page.locator('tbody').evaluate(
            "e => e.innerHTML = '<tr><td colspan=3>발급내역이 존재하지 않습니다.</td></tr>'")
        self.assertEqual(self.bot._read_application_rows(self.page), [])

    def test_hidden_first_table_and_delayed_history(self):
        self.wetax_table([])
        self.page.evaluate('''() => {
            const hidden = document.createElement('table');
            hidden.style.display = 'none';
            document.body.prepend(hidden);
            setTimeout(() => {
                const row = document.querySelector('#tblListIssuDtcnInq tbody').insertRow();
                row.innerHTML = '<td>2026-09-05</td><td>Test User</td><td>출력</td>';
                row.fixtureData = {cvlcptId:'delayed'};
            }, 150);
        }''')
        self.assertFalse(self.page.locator('table').first.is_visible())
        self.assertEqual(self.bot._wait_application_rows(self.page)[0]['request_id'], 'delayed')

    def status_table(self, status):
        self.page.set_content('''<table id="tblListIssuDtcnInq">
            <thead><tr><th>발급일</th><th>납세자명</th><th>민원상태</th><th>출력</th></tr></thead>
            <tbody></tbody></table>''')
        self.page.evaluate('''status => {
            window.jQuery = row => ({data: key => row.fixtureData});
            const row = document.querySelector('tbody').insertRow();
            row.innerHTML = '<td>2026-11-11</td><td>Test User</td><td>' + status + '</td><td>출력</td>';
            row.fixtureData = {cvlcptId:'new'};
        }''', status)

    def set_status(self, status):
        self.page.evaluate("s => { document.querySelectorAll('tbody td')[2].textContent = s; }", status)

    def test_completed_request_is_not_waited_for(self):
        self.status_table('완료')
        self.bot.submitted_request_id = 'new'
        self.bot._refresh_application_page = Mock()
        self.bot._wait_request_completed()
        self.bot._refresh_application_page.assert_not_called()

    def test_waits_until_request_status_becomes_complete(self):
        self.status_table('신청')
        self.bot.submitted_request_id = 'new'
        self.bot._refresh_application_page = Mock(
            side_effect=lambda: self.set_status('완료'))
        self.page.wait_for_timeout = Mock()
        with patch.object(APP, 'WETAX_RESULT_WAIT_SEC', 360):
            self.bot._wait_request_completed()
        self.bot._refresh_application_page.assert_called_once()

    def test_request_never_completing_stops_without_resubmit(self):
        self.status_table('신청')
        self.bot.submitted_request_id = 'new'
        self.bot._refresh_application_page = Mock()
        with patch.object(APP, 'WETAX_RESULT_WAIT_SEC', -1):
            with self.assertRaisesRegex(RuntimeError, '재신청하지 말고'):
                self.bot._wait_request_completed()

    def test_rejected_request_stops(self):
        self.status_table('반려')
        self.bot.submitted_request_id = 'new'
        with self.assertRaises(RuntimeError):
            self.bot._wait_request_completed()

    def test_identical_tax_labels_have_distinct_tax_ids(self):
        self.page.set_content('<table id="popTxtDtcn"><tbody></tbody></table>')
        self.page.evaluate('''() => {
            window.jQuery = row => ({data: key => row.fixtureData});
            for (const id of ['tax1','tax2']) {
                const row = document.querySelector('tbody').insertRow();
                row.innerHTML = '<td><input type=checkbox name=chkItem></td>' +
                    '<td>Same</td><td>Target</td><td>District</td><td>202501</td>';
                row.fixtureData = {txpmNo:id};
            }
        }''')
        rows = self.bot._read_search_rows()
        self.assertEqual([r['key'] for r in rows], ['txpm:tax1','txpm:tax2'])

    def test_browser_submission_checks_only_selected_row(self):
        history = ('<table><thead><tr><th>신청번호</th><th>납세자</th></tr></thead>'
                   '<tbody><tr><td>old</td><td>Test User</td></tr></tbody></table>')
        self.page.context.route('**/*', lambda route: route.fulfill(
            status=200, content_type='text/html; charset=utf-8', body=history))
        self.bot.ctx = self.page.context
        self.page.set_content('''
            <input id="bgngTxyr"><input id="endTxyr">
            <button id="btnSearchTxtDtcn" onclick="fetch('/search?bgngTxyr=2025&endTxyr=2025')">Search</button>
            <table><tbody>
            <tr><td><input name="chkItem" type="checkbox"></td>
            <td>A</td><td>Target</td><td>District</td><td>202501</td></tr>
            <tr><td><input name="chkItem" type="checkbox" checked></td>
            <td>B</td><td>Other</td><td>District</td><td>202501</td></tr>
            </tbody></table>
            <button id="btnConfirm" onclick="window.confirmed = Array.from(
              document.querySelectorAll('input[name=chkItem]')).map(c => c.checked)">OK</button>
            <input id="txtObrgMarkYn" type="checkbox">
            <input id="txtObrgMarkYn2" type="checkbox">
            <button id="btnTxtCtfdIssu" onclick="sessionStorage.setItem('confirmed',
              JSON.stringify(window.confirmed)); location.href='https://test.invalid/G010401M91'">Submit</button>
        ''')
        # A real origin is required for sessionStorage; retain the fixture after navigation.
        html = self.page.content()
        self.page.goto('https://test.invalid/apply')
        self.page.set_content(html)
        selected = self.bot._read_search_rows()[0]
        selected['year'] = 2025
        self.bot.issue_selected([selected])
        self.assertEqual(self.page.evaluate("sessionStorage.getItem('confirmed')"), '[true,false]')
        self.assertEqual(self.bot.application_ids_before, {'old'})

    def test_request_row_uses_confirmed_id_even_after_later_requests(self):
        # 가의 신청 뒤에 다른 사람·같은 사람의 신청이 더 생겨도 확정한 신청번호의 행만 고른다.
        self.page.set_content('''<table id="tblListIssuDtcnInq">
            <thead><tr><th>납세자명</th><th>민원상태</th><th>출력</th></tr></thead>
            <tbody></tbody></table>''')
        self.page.evaluate('''() => {
            window.jQuery = row => ({data: key => row.fixtureData});
            for (const [id, who] of [['r3','Other'], ['r2','Test User'], ['r1','Test User']]) {
                const row = document.querySelector('tbody').insertRow();
                row.innerHTML = '<td>' + who + '</td><td>완료</td><td>출력</td>';
                row.fixtureData = {cvlcptId: id};
            }
        }''')
        row = self.bot._request_row('r1', 'Test User')
        self.assertEqual(row.get_attribute('data-wetax-verified-request-id'), 'r1')
        with self.assertRaisesRegex(RuntimeError, '납세자 이름이'):
            self.bot._request_row('r3', 'Test User')
        with self.assertRaisesRegex(RuntimeError, '재신청하지 말고'):
            self.bot._request_row('gone', 'Test User')

    def open_print_fixture(self, *, top_level=False, rendered_pages=3, white=False, beforeprint=False):
        history = '''<table><thead><tr><th>신청번호</th><th>납세자</th><th>출력</th></tr></thead>
            <tbody><tr><td>old</td><td>Test User</td><td>
            <button onclick="window.oldClicked=true">출력</button></td></tr>
            <tr><td>new</td><td>Test User</td><td>
            <button onclick="window.open('/customLayout.jsp')">출력</button></td></tr></tbody></table>'''
        viewer = '''
            <button id="printButton">Print</button><div id="printContainer"></div>
            <script>
              const historyPage = window.top.opener;
              window.PDFViewerApplication = {pagesCount: 3, pdfDocument: {getData: async () => {
                historyPage.rawPdfRequested = true;
                return new TextEncoder().encode('%PDF-1.4 raw fixture');
              }}};
              const nativePrint = window.print;
              const render = async () => {
                const container = document.querySelector('#printContainer');
                for (let i = 0; i < RENDERED_PAGES; ++i) {
                  const canvas = document.createElement('canvas');
                  canvas.width = 210;
                  canvas.height = 297;
                  const ctx = canvas.getContext('2d');
                  ctx.fillStyle = 'white';
                  ctx.fillRect(0, 0, 210, 297);
                  ctx.fillStyle = WHITE ? 'white' : ['red', 'green', 'blue'][i];
                  ctx.fillRect(20, 20, 170, 257);
                  if (i === 1) {
                    const blob = await new Promise(resolve => canvas.toBlob(resolve));
                    const img = new Image();
                    img.src = URL.createObjectURL(blob);
                    container.append(img);
                    await img.decode();
                  } else {
                    container.append(canvas);
                  }
                }
              };
              if (BEFOREPRINT) {
                window.addEventListener('beforeprint', render);
              } else {
                window.print = async () => {
                  await render();
                  nativePrint.call(window);
                  const container = document.querySelector('#printContainer');
                  for (const img of container.querySelectorAll('img')) URL.revokeObjectURL(img.src);
                  container.replaceChildren();
                };
              }
              document.querySelector('#printButton').onclick = () => {
                historyPage.printClicked = true;
                setTimeout(() => window.print(), 20);
              };
            </script>'''.replace('RENDERED_PAGES', str(rendered_pages)).replace(
                'WHITE', str(white).lower()).replace('BEFOREPRINT', str(beforeprint).lower())

        def serve(route):
            if route.request.url.endswith('/customLayout.jsp'):
                body = viewer if top_level else '<iframe src="/viewer.jsp"></iframe>'
            elif route.request.url.endswith('/viewer.jsp'):
                body = viewer
            else:
                body = history
            route.fulfill(status=200, content_type='text/html; charset=utf-8', body=body)

        self.page.context.route('**/*', serve)
        self.page.goto('https://test.invalid/G010401M91')
        self.bot.ctx = self.page.context
        self.bot.application_ids_before = {'old'}

    def test_official_print_uses_new_request_popup_and_keeps_page_order(self):
        for top_level in (False, True):
            with self.subTest(top_level=top_level):
                self.context.unroute('**/*')
                self.open_print_fixture(top_level=top_level)
                self.assert_official_print()

    def test_official_print_waits_for_beforeprint_render(self):
        self.open_print_fixture(beforeprint=True)
        self.assert_official_print()

    def assert_official_print(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as temp:
            with patch.object(APP, 'OUT_DIR', Path(temp)):
                out = self.bot.print_certificate('Test User')
                self.assertEqual(list(Path(temp).iterdir()), [out])
                with pdfium.PdfDocument(out) as pdf:
                    self.assertEqual(len(pdf), 3)
                    for i, pdf_page in enumerate(pdf):
                        with closing(pdf_page):
                            width, height = pdf_page.get_size()
                            self.assertAlmostEqual(width, 594.96, delta=1)
                            self.assertAlmostEqual(height, 841.92, delta=1)
                            self.assertTrue(list(pdf_page.get_objects(
                                filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])))
                            with closing(pdf_page.render(rev_byteorder=True)) as bitmap:
                                offset = (bitmap.height // 2) * bitmap.stride + (bitmap.width // 2) * bitmap.n_channels
                                rgb = list(bitmap.buffer[offset:offset + 3])
                                self.assertEqual(rgb.index(max(rgb)), i)
        self.assertEqual(self.bot.submitted_request_id, 'new')
        self.assertIsNone(self.page.evaluate('window.oldClicked'))
        self.assertIs(self.page.evaluate('window.printClicked'), True)
        self.assertIsNone(self.page.evaluate('window.rawPdfRequested'))
        self.assertEqual(len(self.page.context.pages), 1)

    def test_incomplete_print_render_is_not_replaced_with_internal_pdf(self):
        self.open_print_fixture(rendered_pages=2)
        self.assert_print_fails_without_file('인쇄 이미지')

    def test_blank_render_is_not_replaced_with_internal_pdf(self):
        self.open_print_fixture(white=True)
        self.assert_print_fails_without_file('빈 쪽')

    def test_wrong_output_page_count_is_not_replaced_with_internal_pdf(self):
        from playwright.sync_api import Page

        self.open_print_fixture()
        one_page = self.page.pdf()
        with patch.object(Page, 'pdf', return_value=one_page):
            self.assert_print_fails_without_file('쪽수와 다릅니다')

    def test_invalid_pdf_is_not_replaced_with_internal_pdf(self):
        from playwright.sync_api import Page

        self.open_print_fixture()
        with patch.object(Page, 'pdf', return_value=b'<html>bad output</html>'):
            self.assert_print_fails_without_file('PDF 형식이 아닙니다')

    def assert_print_fails_without_file(self, message):
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(APP, 'OUT_DIR', Path(temp)), \
                    patch.object(APP, 'PRINT_RENDER_WAIT_SEC', 1, create=True):
                with self.assertRaisesRegex(RuntimeError, message):
                    self.bot.print_certificate('Test User')
                self.assertEqual(list(Path(temp).iterdir()), [])
        self.assertIs(self.page.evaluate('window.printClicked'), True)
        self.assertIsNone(self.page.evaluate('window.rawPdfRequested'))
        self.assertEqual(len(self.page.context.pages), 1)


class PasswordStorageTests(unittest.TestCase):
    """인증서 비밀번호는 DPAPI 암호문으로만 저장한다."""

    def migrate(self, cfg, restored_pw, protect=None):
        """App 생성 시 저장값 복원 뒤 부르는 처리만 떼어 검사한다(Tk 창 없이)."""
        app = Mock()
        app.cfg = dict(cfg)
        app.pw_var.get.return_value = restored_pw
        saved = []
        patches = [patch.object(APP, 'save_config', side_effect=lambda c: saved.append(dict(c)))]
        if protect is not None:
            patches.append(patch.object(APP, '_protect', side_effect=protect))
        for p in patches:
            p.start()
        try:
            APP.App._migrate_legacy_password(app)
        finally:
            for p in patches:
                p.stop()
        return app, saved

    def test_protect_refuses_without_dpapi(self):
        with patch.dict('sys.modules', {'win32crypt': None}):
            with self.assertRaises(ImportError):
                APP._protect('secret')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows DPAPI')
    def test_dpapi_round_trip(self):
        token = APP._protect('비밀123')
        self.assertTrue(token.startswith('dpapi:'))
        self.assertNotIn('비밀123', token)
        self.assertEqual(APP._unprotect(token), '비밀123')

    def test_legacy_b64_password_is_reencrypted_on_start(self):
        legacy = 'b64:' + base64.b64encode('secret'.encode()).decode()
        self.assertEqual(APP._unprotect(legacy), 'secret')   # 예전 값도 읽을 수는 있다
        app, saved = self.migrate({'cert_password': legacy}, 'secret', protect=lambda pw: 'dpapi:X')
        self.assertEqual(saved[-1]['cert_password'], 'dpapi:X')

    def test_legacy_password_is_removed_when_encryption_fails(self):
        def fail(pw):
            raise ImportError('no win32crypt')
        app, saved = self.migrate({'cert_password': 'plain-secret'}, 'plain-secret', protect=fail)
        self.assertNotIn('cert_password', saved[-1])
        app.save_pw_var.set.assert_called_once_with(False)
        app.pw_var.set.assert_not_called()          # 이번 실행에는 입력칸 값을 그대로 쓴다

    def test_dpapi_password_is_left_alone(self):
        app, saved = self.migrate({'cert_password': 'dpapi:unreadable'}, '')
        self.assertEqual(saved, [])

    def test_app_start_restores_then_migrates(self):
        # 시작 순서(복원 -> 정리)가 바뀌면 예전 값이 입력칸에 채워지기 전에 지워진다.
        import inspect
        src = inspect.getsource(APP.App._build)
        self.assertLess(src.index('_unprotect(self.cfg["cert_password"])'),
                        src.index('self._migrate_legacy_password()'))

    def test_run_does_not_save_when_encryption_fails(self):
        app = Mock()
        app.name_var.get.return_value = '테스트'
        app.rrn1_var.get.return_value = '000000'
        app.rrn2_var.get.return_value = '0000000'
        app.pw_var.get.return_value = 'secret'
        app.cert_idx_var.get.return_value = '1'
        app.year1_var.get.return_value = '2025'
        app.year2_var.get.return_value = '2025'
        app.save_pw_var.get.return_value = True
        app.cfg = {'cert_password': 'dpapi:old'}
        app._cert_index.return_value = 1
        app._store_settings.side_effect = lambda *a: APP.App._store_settings(app, *a)
        saved = []
        with patch.object(APP, '_protect', side_effect=ImportError('no win32crypt')), \
                patch.object(APP, 'save_config', side_effect=lambda c: saved.append(dict(c))), \
                patch.object(APP.messagebox, 'showwarning') as warning:
            APP.App.on_run(app)
        self.assertNotIn('cert_password', saved[-1])
        self.assertNotIn('secret', repr(saved))
        app.save_pw_var.set.assert_called_once_with(False)
        warning.assert_called_once()
        app._start_job.assert_called_once()   # 저장만 건너뛰고 실행은 계속한다


class DelegateExcelTests(unittest.TestCase):
    """위택스는 공유 문자열 셀만 받는다: A3/B3 문자열만 바뀌고 나머지는 원본 그대로여야 한다."""

    def test_only_name_and_rrn_strings_change(self):
        import re
        import zipfile
        from xml.sax.saxutils import unescape
        with tempfile.TemporaryDirectory() as tmp, patch.object(APP, 'OUT_DIR', Path(tmp)):
            out = APP.make_delegate_excel('홍&길동', '999999-9999999')  # 서식 원본 B3와 다른 가짜 번호
            with zipfile.ZipFile(APP.TEMPLATE_XLSX) as src, zipfile.ZipFile(out) as dst:
                self.assertEqual(src.namelist(), dst.namelist())
                for name in src.namelist():
                    if name != 'xl/sharedStrings.xml':
                        self.assertEqual(src.read(name), dst.read(name), name)
                sheet = src.read('xl/worksheets/sheet1.xml').decode('utf-8')

                def index(cell):
                    return int(re.search(r'<c r="%s"[^>]*t="s"[^>]*>\s*<v>(\d+)</v>' % cell,
                                         sheet).group(1))

                def items(zf):
                    return re.findall(r'<si>(.*?)</si>', zf.read('xl/sharedStrings.xml').decode('utf-8'),
                                      flags=re.S)

                before, after = items(src), items(dst)
                self.assertEqual(len(before), len(after))
                changed = {i for i, (a, b) in enumerate(zip(before, after)) if a != b}
                self.assertEqual(changed, {index('A3'), index('B3')})
                self.assertEqual(unescape(re.sub(r'</?t>', '', after[index('A3')])), '홍&길동')
                self.assertEqual(unescape(re.sub(r'</?t>', '', after[index('B3')])), '999999-9999999')


class WetaxFlowTests(unittest.TestCase):
    """위임자 등록·위임자 선택 흐름을 위택스 마크업을 흉내 낸 로컬 HTML로 확인한다."""

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch(headless=True, channel='chrome')
        except Exception:
            try:
                cls.browser = cls.playwright.chromium.launch(headless=True)
            except Exception:
                cls.playwright.stop()
                raise

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.context = self.browser.new_context()
        self.page = self.context.new_page()
        self.page.wait_for_timeout = lambda ms: None   # 고정 대기를 없애 테스트를 빠르게 한다
        self.bot = APP.WetaxBot(Mock(), '', stop_event=threading.Event())
        self.bot._attach_page(self.page)
        self.page.set_default_timeout(5000)

    def tearDown(self):
        self.context.close()

    def serve(self, html):
        self.context.route('**/*', lambda route: route.fulfill(
            status=200, content_type='text/html; charset=utf-8', body=html))

    def test_register_delegate_uploads_verifies_consents_and_registers(self):
        self.serve('''
            <select id="anmQlfcCd"><option value="01">개인</option><option value="02">세무사</option></select>
            <input id="file_upload_0_" type="file">
            <button id="btnVerifyDlgp" onclick="document.getElementById('consent').style.display='block'">검증</button>
            <div id="consent" style="display:none">
              <input id="divAttentionYn" type="checkbox" style="opacity:0;position:absolute">
              <label for="divAttentionYn">동의합니다</label>
            </div>
            <button id="btnRegisterDlgp" onclick="window.registered = {
                kind: document.getElementById('anmQlfcCd').value,
                file: document.getElementById('file_upload_0_').files[0].name,
                agreed: document.getElementById('divAttentionYn').checked}">등록</button>
        ''')
        with tempfile.TemporaryDirectory() as tmp:
            xlsx = Path(tmp) / 'upload.xlsx'
            xlsx.write_bytes(b'fixture')
            self.bot.register_delegate(xlsx)
        self.assertEqual(self.page.evaluate('window.registered'),
                         {'kind': '02', 'file': 'upload.xlsx', 'agreed': True})

    ROW = ("<tr><td><input type=radio name=rdo_tbl_listDlgpUser id={id} style=display:none>"
           "<label for={id}>선택</label></td><td>{name}</td><td>{rrn}-*******</td></tr>")

    def delegate_page(self, rows, popup_delay_ms=0, rows_delay_ms=0):
        """위임자 목록 팝업(iframe)과 발급대상 조회 팝업을 흉내 낸다. 목록 검색 버튼은 이름이 든
        fetch 요청의 응답이 온 뒤(rows_delay_ms 뒤)에 rows(HTML)를 표에 붙인다 - 실제 위택스처럼
        응답 뒤에 그려진다."""
        rows_js = json.dumps(rows).replace('"', '&quot;')
        frame = (
            "<input id='condDlgpNm'><input id='condDlgpNoEnc1'><input id='condDlgpNoEnc2'>"
            "<table><tbody id='rows'>"
            "<tr style='display:none'><td><input type='radio' name='rdo_tbl_listDlgpUser' id='tpl'></td></tr>"
            "</tbody></table>"
            "<button id='btnDlgpSearch' onclick=\"fetch('/dlgp?nm=' + encodeURIComponent("
            "document.getElementById('condDlgpNm').value)).then(() => setTimeout(() => "
            "document.getElementById('rows').insertAdjacentHTML('beforeend', " + rows_js + "), "
            + str(rows_delay_ms) + "))\">조회</button>"
            "<button id='btnDlgpSelect' onclick=\"parent.window.chosen = document.querySelector('input:checked').id;"
            "parent.document.querySelector('iframe').style.display='none'\">선택</button>"
        )
        show = "document.getElementById('pop').style.display='block'"
        if popup_delay_ms:
            show = f"setTimeout(() => {show}, {popup_delay_ms})"
        return f'''
            <button id="btnDlgpLst">납세자 조회</button>
            <iframe name="cmnPopup_dlgp" srcdoc="{html.escape(frame, quote=True)}"></iframe>
            <button id="btnTxtDtcn" onclick="{show}">발급대상 조회</button>
            <div id="pop" style="display:none">
              <select id="ctpv"><option value="11">서울</option><option value="99999">전국</option></select>
              <input id="ms-selectall" type="checkbox">
            </div>
        '''

    def test_delegate_selection_picks_matching_row_and_opens_search(self):
        self.serve(self.delegate_page(self.ROW.format(id='r1', name='다른사람', rrn='111111')
                                      + self.ROW.format(id='r2', name='테스트', rrn='000000')))
        wait_captcha = Mock()
        self.bot.open_target_search('테스트', '000000-0000000', wait_captcha)
        self.assertEqual(self.page.evaluate('window.chosen'), 'r2')
        self.assertEqual(self.page.input_value('#ctpv'), '99999')
        self.assertTrue(self.page.is_checked('#ms-selectall'))
        wait_captcha.assert_not_called()

    def test_exact_name_cell_beats_row_that_merely_contains_the_name(self):
        self.serve(self.delegate_page(self.ROW.format(id='r1', name='테스트맨', rrn='000000')
                                      + self.ROW.format(id='r2', name='테스트', rrn='000000')))
        self.bot.open_target_search('테스트', '000000-0000000', Mock())
        self.assertEqual(self.page.evaluate('window.chosen'), 'r2')

    def test_is_delegate_registered_only_reads_the_list(self):
        self.serve(self.delegate_page(self.ROW.format(id='r1', name='테스트', rrn='000000')))
        self.assertTrue(self.bot.is_delegate_registered('테스트', '000000-0000000'))
        self.assertIsNone(self.page.evaluate('window.chosen'))     # [선택]을 누르지 않는다
        self.serve(self.delegate_page(self.ROW.format(id='r1', name='다른사람', rrn='000000')))
        started = time.monotonic()
        self.assertFalse(self.bot.is_delegate_registered('테스트', '000000-0000000'))
        self.assertLess(time.monotonic() - started, 7)             # 응답을 본 뒤 3초 안에 '없음' 판정

    def test_slow_popup_is_not_mistaken_for_captcha(self):
        del self.page.wait_for_timeout                              # 실제 시간 흐름이 필요하다
        self.serve(self.delegate_page(self.ROW.format(id='r1', name='테스트', rrn='000000'),
                                      popup_delay_ms=1500))
        wait_captcha = Mock()
        with patch.object(APP, 'solve_and_fill_captcha') as solve:
            self.bot.open_target_search('테스트', '000000-0000000', wait_captcha)
        solve.assert_not_called()
        wait_captcha.assert_not_called()
        self.assertEqual(self.page.input_value('#ctpv'), '99999')

    def test_selection_waits_for_rows_drawn_long_after_the_response(self):
        del self.page.wait_for_timeout
        # 응답은 바로 오지만 행은 한참 뒤 그려진다. 등록 전 확인의 짧은 "없음" 판정 시간을 0.5초로
        # 줄여도, 발급 전 선택은 그 시간에 매이지 않고 15초 한도까지 기다려 행을 고른다.
        self.serve(self.delegate_page(self.ROW.format(id='r1', name='테스트', rrn='000000'),
                                      rows_delay_ms=1500))
        with patch.object(APP, 'DELEGATE_ABSENT_AFTER_RESPONSE_MS', 500):
            self.bot.open_target_search('테스트', '000000-0000000', Mock())
        self.assertEqual(self.page.evaluate('window.chosen'), 'r1')

    def test_missing_or_unreflected_select_all_stops(self):
        self.serve('<select id="ctpv"><option value="99999">전국</option></select>')
        self.page.goto('https://test.invalid/apply')
        with self.assertRaisesRegex(RuntimeError, 'ms-selectall'):
            self.bot._select_all_tax_kinds(timeout_ms=300)
        self.serve('<input id="ms-selectall" type="checkbox" onclick="return false">')
        self.page.goto('https://test.invalid/apply')
        with self.assertRaisesRegex(RuntimeError, '반영되지 않았습니다'):
            self.bot._select_all_tax_kinds(timeout_ms=300)

    # -- 과세내역 검색: 응답과 표 갱신을 보고 읽는다 -----------------------------------------
    def search_page(self, data, *, delay_ms=0, rerender=True, initial=None):
        """발급대상 조회 팝업의 연도별 검색을 흉내 낸다. 검색 버튼은 delay_ms 뒤 연도가 든 fetch
        요청을 보내고, 응답이 오면 표를 다시 그린다(rerender=False면 요청만 보내고 표는 그대로)."""
        return f'''
            <input id="bgngTxyr"><input id="endTxyr">
            <button id="btnSearchTxtDtcn">검색</button>
            <div id="popTxtDtcn"><table><tbody id="rows"></tbody></table></div>
            <script>
              const DATA = {json.dumps(data)};
              window.jQuery = row => ({{data: () => row.fixtureData}});
              function render(year) {{
                const body = document.getElementById('rows');
                body.innerHTML = '';
                for (const [id, label] of (DATA[year] || [])) {{
                  const row = body.insertRow();
                  row.innerHTML = '<td><input type=checkbox name=chkItem></td><td>' + label
                    + '</td><td>Target</td><td>District</td><td>' + year + '01</td>';
                  row.fixtureData = {{txpmNo: id}};
                }}
              }}
              if ({json.dumps(initial)}) render({json.dumps(initial)});
              document.getElementById('btnSearchTxtDtcn').onclick = () => {{
                const year = document.getElementById('bgngTxyr').value;
                setTimeout(() => fetch('/search?bgngTxyr=' + year + '&endTxyr=' + year)
                  .then(() => {{ if ({json.dumps(rerender)}) render(year); }}), {delay_ms});
              }};
            </script>
        '''

    def search_keys(self, year):
        return [r['key'] for r in self.bot.search_year(year)]

    def test_search_waits_for_slow_response_instead_of_reading_an_empty_table(self):
        del self.page.wait_for_timeout
        # 예전 고정 대기(2.5초)보다 늦게 응답하면 빈 표를 0건으로 읽었다.
        self.serve(self.search_page({'2025': [['t1', '재산세']]}, delay_ms=3000))
        self.page.goto('https://test.invalid/apply')
        self.assertEqual(self.search_keys(2025), ['txpm:t1'])

    def test_table_left_unchanged_for_another_year_stops(self):
        self.serve(self.search_page({'2024': [['t1', '재산세']]}, rerender=False, initial='2024'))
        self.page.goto('https://test.invalid/apply')
        self.assertEqual(self.search_keys(2024), ['txpm:t1'])
        with self.assertRaisesRegex(RuntimeError, '갱신되지 않아'):
            self.bot.search_year(2025)

    def test_same_year_search_may_show_the_same_table(self):
        self.serve(self.search_page({'2025': [['t1', '재산세']]}, rerender=False, initial='2025'))
        self.page.goto('https://test.invalid/apply')
        self.assertEqual(self.search_keys(2025), ['txpm:t1'])
        self.assertEqual(self.search_keys(2025), ['txpm:t1'])

    def test_same_rows_redrawn_for_another_year_are_accepted(self):
        # 두 연도에 같은 납세번호가 나올 수 있다(collect_tax_items가 한 번만 둔다). 표가 새로
        # 그려졌으면 행이 같아도 "갱신되지 않음"이 아니다.
        self.serve(self.search_page({'2024': [['t1', '재산세']], '2025': [['t1', '재산세']]}, initial='2024'))
        self.page.goto('https://test.invalid/apply')
        self.assertEqual(self.search_keys(2024), ['txpm:t1'])
        self.assertEqual(self.search_keys(2025), ['txpm:t1'])

    def test_empty_result_after_response_is_zero_rows(self):
        self.serve(self.search_page({'2024': [['t1', '재산세']], '2025': []}, initial='2024'))
        self.page.goto('https://test.invalid/apply')
        self.assertEqual(self.search_keys(2025), [])

    def test_total_text_and_paging_on_the_popup_mark_the_count_as_unverified(self):
        html_page = self.search_page({'2025': [['t1', '재산세']]})
        paging = '<div class="paging">{}</div>'.format
        cases = [
            ('총 1건', False), ('총 3건', True), ('총 1건' + paging('<a>1</a><a>2</a>'), False),
            ('총 3건' + paging('1'), True),
            (paging('1 2'), True), (paging('<a>1</a> <a>2</a>'), True), (paging('1/3'), True),
            (paging(''), False), (paging('<strong>1</strong>'), False), (paging('1/1'), False),
            (paging('<select><option>10</option><option>20</option></select><b>1</b>'), False),
            (paging('<b>1</b><a style="display:none">2</a>'), False),
            (paging('<b>1</b><button>다음</button>'), True),
            (paging('<b>1</b><a href="#" class="btn_next" onclick="goPage(2); return false">&gt;</a>'), True),
            (paging('<b>1</b><a href="#" class="btn_next" onclick="goPage(1); return false">&gt;</a>'), False),
            (paging('<b>1</b><button disabled>다음</button>'), False),
            (paging('<ul><li><a>1</a></li><li class="disabled"><a>다음</a></li></ul>'), False),
        ]
        for extra, marked in cases:
            with self.subTest(extra=extra):
                self.bot.count_check_notes = {}
                self.serve(html_page.replace('<div id="popTxtDtcn">', '<div id="popTxtDtcn">' + extra))
                self.page.goto('https://test.invalid/apply')
                self.assertEqual(self.search_keys(2025), ['txpm:t1'])
                self.assertEqual(bool(APP.count_check_note(self.bot)), marked)

    def test_failed_search_response_stops(self):
        self.serve(self.search_page({'2025': [['t1', '재산세']]}))
        self.context.route('**/search*', lambda route: route.fulfill(status=500, body='error'))
        self.page.goto('https://test.invalid/apply')
        with self.assertRaisesRegex(RuntimeError, 'HTTP 500'):
            self.bot.search_year(2025)

    def test_no_request_falls_back_to_fixed_wait(self):
        self.serve('''
            <input id="bgngTxyr"><input id="endTxyr"><button id="btnSearchTxtDtcn">검색</button>
            <table><tbody><tr><td><input type=checkbox name=chkItem></td><td>A</td><td>T</td>
            <td>D</td><td>202501</td></tr></tbody></table>''')
        self.page.goto('https://test.invalid/apply')
        with patch.object(APP, 'SEARCH_RESPONSE_TIMEOUT_MS', 300):
            self.assertEqual(len(self.bot.search_year(2025)), 1)
        self.assertTrue(any('고정 대기' in str(c.args[0]) for c in self.bot.log.call_args_list))

    def test_missing_year_inputs_report_in_korean(self):
        from playwright.sync_api import Error
        self.serve('<button id="btnSearchTxtDtcn">검색</button>')
        self.page.goto('https://test.invalid/apply')
        with self.assertRaises(Error) as caught:
            self.bot.search_year(2025)
        self.assertIn('과세연도 입력칸', str(caught.exception))


class BatchListTests(unittest.TestCase):
    def parse(self, rows):
        return APP_BATCH.parse_rows(list(enumerate(rows, start=1)))

    def test_header_numbers_and_year_order(self):
        people = self.parse([
            ('이름', '주민등록번호', '시작연도', '끝연도'),
            ('테스트', '000000-0000000', 2025, 2023),
            ('둘째', 1234567890123, '2024', '2024'),   # 숫자 셀·문자 연도도 받는다
            (None, None, None, None),
        ])
        self.assertEqual([(p.row, p.name, p.rrn, p.years) for p in people], [
            (2, '테스트', '000000-0000000', [2023, 2024, 2025]),
            (3, '둘째', '123456-7890123', [2024]),
        ])

    def test_leading_zero_rrn_saved_as_number_is_restored(self):
        people = self.parse([('영', 101000000, 2025, 2025)])
        self.assertEqual(people[0].rrn, '000010-1000000')

    def test_every_bad_row_is_reported_and_nothing_starts(self):
        with self.assertRaises(APP_BATCH.BatchListError) as ctx:
            self.parse([
                ('', '000000-0000000', 2025, 2025),
                ('짧음', '12345', 2025, 2025),
                ('범위', '000000-0000001', 2010, 2025),
                ('연도', '000000-0000002', '25', 2025),
                ('중복', '000000-0000003', 2025, 2025),
                ('중복2', '0000000000003', 2025, 2025),
            ])
        errors = ctx.exception.errors
        self.assertEqual([e.split('행')[0] for e in errors], ['1', '2', '3', '4', '6'])
        self.assertIn('5행과', errors[-1])

    def test_empty_and_too_many(self):
        with self.assertRaises(APP_BATCH.BatchListError):
            self.parse([('이름', '주민번호', '시작', '끝')])
        rows = [(f'P{i}', str(i).zfill(13), 2025, 2025) for i in range(501)]
        with self.assertRaisesRegex(APP_BATCH.BatchListError, '500'):
            self.parse(rows)

    def test_reads_real_xlsx_without_modifying_it(self):
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / '명단.xlsx'
            wb = Workbook()
            wb.active.append(['이름', '주민등록번호', '시작연도', '끝연도'])
            wb.active.append(['테스트', '000000-0000000', 2024, 2025])
            wb.save(path)
            before = path.read_bytes()
            people = APP_BATCH.read_batch_list(path)
            self.assertEqual(path.read_bytes(), before)
        self.assertEqual(people[0].years, [2024, 2025])


class BatchListBoundaryTests(unittest.TestCase):
    """명단 검사의 경계값: 연도 차이 10/11, 인원 500/501, 주민번호 12/13/14자리, 연도 3/4/5자리.
    기대값은 wetax/batch.py 상수(MAX_YEAR_SPAN, MAX_PEOPLE)와 docs/business-rules.md 예시 기준."""

    def parse(self, rows):
        return APP_BATCH.parse_rows(list(enumerate(rows, start=1)))

    def errors_of(self, rows):
        with self.assertRaises(APP_BATCH.BatchListError) as ctx:
            self.parse(rows)
        return ctx.exception.errors

    def test_year_span_of_exactly_ten_is_allowed(self):
        # 문서 예시: 2015~2025(11개 연도)는 허용
        people = self.parse([('테스트', '000000-0000000', 2015, 2025)])
        self.assertEqual(people[0].years, list(range(2015, 2026)))
        self.assertEqual(len(people[0].years), APP_BATCH.MAX_YEAR_SPAN + 1)

    def test_year_span_of_eleven_is_rejected(self):
        # 문서 예시: 2014~2025는 거부
        errors = self.errors_of([('테스트', '000000-0000000', 2014, 2025)])
        self.assertEqual(len(errors), 1)
        self.assertIn('1행', errors[0])
        self.assertIn(f'최대 {APP_BATCH.MAX_YEAR_SPAN}년', errors[0])

    def test_reversed_years_use_the_same_span_limit(self):
        people = self.parse([('테스트', '000000-0000000', 2025, 2015)])
        self.assertEqual(people[0].years, list(range(2015, 2026)))
        with self.assertRaises(APP_BATCH.BatchListError):
            self.parse([('테스트', '000000-0000000', 2025, 2014)])

    def test_same_start_and_end_year_is_one_year(self):
        people = self.parse([('테스트', '000000-0000000', 2025, 2025)])
        self.assertEqual(people[0].years, [2025])

    def test_exactly_max_people_is_allowed(self):
        rows = [(f'P{i}', str(i).zfill(13), 2025, 2025) for i in range(APP_BATCH.MAX_PEOPLE)]
        self.assertEqual(len(self.parse(rows)), 500)

    def test_one_over_max_people_is_rejected_with_count(self):
        rows = [(f'P{i}', str(i).zfill(13), 2025, 2025) for i in range(APP_BATCH.MAX_PEOPLE + 1)]
        errors = self.errors_of(rows)
        self.assertEqual(len(errors), 1)
        self.assertIn('현재 501명', errors[0])

    def test_rrn_text_must_have_exactly_13_digits(self):
        self.assertEqual(self.parse([('t', '000000-000000a1', 2025, 2025)])[0].rrn, '000000-0000001')
        for bad in ('000000-000000', '000000-00000000'):          # 12자리, 14자리
            with self.subTest(rrn=bad):
                errors = self.errors_of([('t', bad, 2025, 2025)])
                self.assertIn('13자리', errors[0])
                self.assertNotIn(bad, errors[0])                 # 오류 문구에 주민번호를 넣지 않는다

    def test_numeric_rrn_cell_digit_boundaries(self):
        # 숫자 셀: 13자리 이하는 앞을 0으로 채워 되살리고, 14자리는 거부한다.
        self.assertEqual(self.parse([('t', 1, 2025, 2025)])[0].rrn, '000000-0000001')
        self.assertEqual(self.parse([('t', 9999999999999, 2025, 2025)])[0].rrn, '999999-9999999')
        self.assertEqual(self.parse([('t', 1234567890123.0, 2025, 2025)])[0].rrn, '123456-7890123')
        self.assertIn('13자리', self.errors_of([('t', 10000000000000, 2025, 2025)])[0])

    def test_year_must_be_exactly_four_digits(self):
        header = ('이름', '주민등록번호', '시작연도', '끝연도')
        for bad in (999, '202', 20250, '20250', '2025.5', 2025.5):
            with self.subTest(year=bad):
                errors = self.errors_of([header, ('t', '000000-0000000', bad, 2025)])
                self.assertIn('2행', errors[0])
                self.assertIn('4자리', errors[0])
                errors = self.errors_of([header, ('t', '000000-0000000', 2025, bad)])
                self.assertIn('4자리', errors[0])
        # 숫자 셀로 읽힌 2025.0 은 2025로 받는다.
        self.assertEqual(self.parse([('t', '000000-0000000', 2025.0, '2025')])[0].years, [2025])

    def test_first_row_with_four_digit_year_is_data_not_header(self):
        people = self.parse([('첫째', '000000-0000000', '2025', '2025')])
        self.assertEqual([(p.row, p.name) for p in people], [(1, '첫째')])

    def test_first_row_with_bad_start_year_stops_the_entire_list(self):
        errors = self.errors_of([
            ('첫째', '000000-0000000', 202, 2025),
            ('둘째', '000000-0000001', 2025, 2025),
        ])
        self.assertEqual(len(errors), 1)
        self.assertIn('1행', errors[0])
        self.assertIn('4자리', errors[0])

    def test_header_like_row_after_the_first_is_an_error(self):
        errors = self.errors_of([
            ('첫째', '000000-0000000', 2025, 2025),
            ('이름', '주민등록번호', '시작연도', '끝연도'),
        ])
        self.assertEqual([e.split('행')[0] for e in errors], ['2'])


class RunInputBoundaryTests(unittest.TestCase):
    """[실행] 화면 입력 검사의 경계값. 창을 띄우지 않고 on_run만 부른다."""

    def run_with(self, y1, y2, rrn1='000000', rrn2='0000000'):
        app = Mock()
        app.name_var.get.return_value = '테스트'
        app.rrn1_var.get.return_value = rrn1
        app.rrn2_var.get.return_value = rrn2
        app.pw_var.get.return_value = 'pw'
        app.year1_var.get.return_value = str(y1)
        app.year2_var.get.return_value = str(y2)
        app.cfg = {}
        with patch.object(APP.messagebox, 'showwarning') as warn:
            APP.App.on_run(app)
        return app, warn

    def test_year_span_of_exactly_ten_starts_the_job(self):
        app, warn = self.run_with(2015, 2025)
        warn.assert_not_called()
        app._start_job.assert_called_once()
        self.assertEqual(app.years, list(range(2015, 2026)))
        self.assertEqual((app.cfg['year1'], app.cfg['year2']), (2015, 2025))

    def test_year_span_of_eleven_is_rejected(self):
        app, warn = self.run_with(2014, 2025)
        warn.assert_called_once()
        app._start_job.assert_not_called()

    def test_reversed_years_are_swapped_before_the_span_check(self):
        app, warn = self.run_with(2025, 2015)
        warn.assert_not_called()
        self.assertEqual((app.cfg['year1'], app.cfg['year2']), (2015, 2025))
        app, warn = self.run_with(2025, 2014)
        app._start_job.assert_not_called()

    def test_rrn_digit_count_boundaries(self):
        for rrn2, ok in (('000000', False), ('0000000', True), ('00000000', False)):  # 12/13/14자리
            with self.subTest(digits=6 + len(rrn2)):
                app, warn = self.run_with(2025, 2025, rrn2=rrn2)
                self.assertEqual(app._start_job.called, ok)
                if not ok:
                    self.assertIn('13자리', warn.call_args.args[1])


class BatchTemplateTests(unittest.TestCase):
    def test_template_has_headers_text_rrn_column_and_reads_back(self):
        from openpyxl import load_workbook
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / '양식.xlsx'
            APP_BATCH.make_template(path)
            wb = load_workbook(path)
            ws = wb.worksheets[0]
            self.assertEqual(wb.sheetnames, ['명단', '작성 방법'])
            self.assertEqual([c.value for c in ws[1]], ['이름', '주민등록번호', '시작연도', '끝연도'])
            self.assertEqual(ws['B2'].number_format, '@')
            self.assertEqual(ws['B501'].number_format, '@')
            self.assertEqual(ws.freeze_panes, 'A2')
            # 빈 양식은 처리할 사람이 없다고 알려야 한다(예시 행이 실수로 처리되지 않게).
            with self.assertRaisesRegex(APP_BATCH.BatchListError, '처리할 사람이 없습니다'):
                APP_BATCH.read_batch_list(path)
            ws.append(['테스트', '000000-0000000', 2024, 2025])
            wb.save(path)
            people = APP_BATCH.read_batch_list(path)
        self.assertEqual([(p.name, p.rrn, p.years) for p in people],
                         [('테스트', '000000-0000000', [2024, 2025])])

    def test_save_template_button_writes_and_opens(self):
        app = Mock()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / '양식.xlsx'
            with patch.object(APP.filedialog, 'asksaveasfilename', return_value=str(path)), \
                    patch.object(APP.os, 'startfile') as open_file:
                APP.App.on_save_template(app)
                self.assertTrue(path.exists())
                open_file.assert_called_once_with(str(path))

    def test_save_template_cancel_does_nothing(self):
        with patch.object(APP.filedialog, 'asksaveasfilename', return_value=''), \
                patch.object(APP, 'make_template') as make:
            APP.App.on_save_template(Mock())
            make.assert_not_called()

    def test_save_template_locked_file_is_reported(self):
        with patch.object(APP.filedialog, 'asksaveasfilename', return_value='C:/x/양식.xlsx'), \
                patch.object(APP, 'make_template', side_effect=PermissionError('locked')), \
                patch.object(APP.messagebox, 'showerror') as error:
            APP.App.on_save_template(Mock())
            self.assertIn('locked', error.call_args.args[1])


class MultiRowDelegateExcelTests(unittest.TestCase):
    def test_rows_are_cloned_with_their_own_strings(self):
        import re
        import zipfile
        people = [('첫째', '999999-9999991'), ('둘&째', '999999-9999992'), ('셋째', '999999-9999993')]
        with tempfile.TemporaryDirectory() as tmp, patch.object(APP, 'OUT_DIR', Path(tmp)):
            out = APP.make_delegate_excel_rows(people)
            with zipfile.ZipFile(APP.TEMPLATE_XLSX) as src, zipfile.ZipFile(out) as dst:
                for name in src.namelist():
                    if name not in ('xl/sharedStrings.xml', 'xl/worksheets/sheet1.xml'):
                        self.assertEqual(src.read(name), dst.read(name), name)
                sheet = dst.read('xl/worksheets/sheet1.xml').decode('utf-8')
                sst = dst.read('xl/sharedStrings.xml').decode('utf-8')
            # openpyxl 로 읽어 실제 셀 값과 셀 종류(공유 문자열)를 확인한다.
            from openpyxl import load_workbook
            ws = load_workbook(out).active
            got = [(ws.cell(r, 1).value, ws.cell(r, 2).value, ws.cell(r, 5).value,
                    ws.cell(r, 6).value, ws.cell(r, 7).value) for r in range(3, 6)]
        self.assertEqual([g[:2] for g in got], people)
        self.assertEqual({g[2:] for g in got}, {('010-0000-0000', 'dd@naver.com', '신고위임')})
        self.assertNotIn('inlineStr', sheet)
        self.assertIn('<dimension ref="A1:G5"/>', sheet)
        count = len(re.findall(r'<si>', sst))
        self.assertIn(f'uniqueCount="{count}"', sst)


class BatchWorkerTests(unittest.TestCase):
    def setUp(self):
        self.people = [APP_BATCH.Person(2, '가', '000000-0000001', [2025]),
                       APP_BATCH.Person(3, '나', '000000-0000002', [2025]),
                       APP_BATCH.Person(4, '다', '000000-0000003', [2025])]
        self.app = app_mock()
        self.app.do_delegate_var.get.return_value = True
        self.app.do_issue_var.get.return_value = True
        self.app.after.side_effect = lambda delay, callback: callback()
        self.app._register_batch.side_effect = lambda *a: APP.App._register_batch(self.app, *a)
        self.app._finish_batch.side_effect = lambda *a: APP.App._finish_batch(self.app, *a)
        self.app._already_registered.side_effect = lambda *a: APP.App._already_registered(self.app, *a)
        self.bot = Mock()
        self.bot.is_delegate_registered.return_value = False      # 기본: 아무도 등록돼 있지 않다
        self.app._ensure_bot.return_value = self.bot
        self.bot.query_tax_items.return_value = [dict(year=2025, key='A')]

        self.events = []

        def submit(bot, name, rrn, items, submitted):
            self.events.append(f'신청 {name}')
            if name == '나':
                raise RuntimeError('제출 실패')
            submitted.append((f'{name}-r', ''))
        self.app._submit.side_effect = submit

        def print_request(request_id, name, label=''):
            self.events.append(f'출력 {request_id}')
            return Path(f'{name}.pdf')
        self.bot.print_request.side_effect = print_request

    def run_batch(self, source):
        with patch.object(APP.threading, 'Thread'), \
                patch.object(APP, 'make_delegate_excel_rows') as make_rows, \
                patch.object(APP, 'make_delegate_excel') as make_one, \
                patch.object(APP.messagebox, 'showinfo') as info, \
                patch.object(APP.messagebox, 'showwarning') as warn:
            make_rows.return_value = Mock()
            make_one.return_value = Mock()
            APP.App._batch_worker(self.app, self.people, source, 'pw', 1, True, True)
            self.make_rows, self.make_one = make_rows, make_one
            self.last_warn = warn
            return info, warn

    def test_failure_continues_and_keeps_list_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / '명단.xlsx'
            source.write_bytes(b'x')
            info, warn = self.run_batch(source)
            self.assertTrue(source.exists())
        self.assertEqual([c.args[0] for c in self.bot.query_tax_items.call_args_list], ['가', '나', '다'])
        self.bot.register_delegate.assert_called_once()        # 명단 전체 한 번에 등록
        message = warn.call_args.args[1]
        self.assertIn('완료 2명 / 실패 1명', message)
        self.assertIn('3행 나: 실패 - 제출 실패', message)
        self.assertNotIn('000000-', message)                     # 결과에 주민번호를 쓰지 않는다
        info.assert_not_called()

    def test_everyone_is_submitted_before_waiting_to_print_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / '명단.xlsx'
            source.write_bytes(b'x')
            self.run_batch(source)
        self.assertEqual(self.events, ['신청 가', '신청 나', '신청 다', '출력 가-r', '출력 다-r'])
        self.assertIn('2행 가: 완료 - PDF 1개', self.warn_message())

    def warn_message(self):
        return self.last_warn.call_args.args[1]

    def test_pending_limit_prints_oldest_before_next_submission(self):
        self.people.append(APP_BATCH.Person(5, '라', '000000-0000004', [2025]))
        with patch.object(APP, 'PENDING_PRINT_LIMIT', 2):
            with tempfile.TemporaryDirectory() as tmp:
                source = Path(tmp) / '명단.xlsx'
                source.write_bytes(b'x')
                self.run_batch(source)
        self.assertEqual(self.events, ['신청 가', '신청 나', '신청 다', '출력 가-r',
                                       '신청 라', '출력 다-r', '출력 라-r'])

    def test_print_failure_is_that_persons_failure_and_others_continue(self):
        def print_request(request_id, name, label=''):
            if name == '가':
                raise RuntimeError('완료가 되지 않았습니다')
            return Path(f'{name}.pdf')
        self.bot.print_request.side_effect = print_request
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / '명단.xlsx'
            source.write_bytes(b'x')
            info, warn = self.run_batch(source)
            self.assertTrue(source.exists())
        message = warn.call_args.args[1]
        self.assertIn('2행 가: 신청 완료·출력 확인 필요', message)
        self.assertIn('신청번호 가-r', message)
        self.assertIn('재신청하지 말고', message)
        self.assertIn('4행 다: 완료 - PDF 1개', message)
        self.assertEqual(self.app._submit.call_count, 3)          # 출력 실패로 신청을 다시 내지 않는다

    def test_failed_submission_after_one_year_still_prints_that_year(self):
        def submit(bot, name, rrn, items, submitted):
            submitted.append((f'{name}-2024', '2024년'))
            if name == '나':
                raise RuntimeError('2025 제출 실패')
            submitted.append((f'{name}-2025', '2025년'))
        self.app._submit.side_effect = submit
        self.bot.print_request.side_effect = lambda rid, name, label='': Path(f'{rid}.pdf')
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / '명단.xlsx'
            source.write_bytes(b'x')
            info, warn = self.run_batch(source)
        self.assertIn('나-2024', [c.args[0] for c in self.bot.print_request.call_args_list])
        self.assertIn('3행 나: 실패 - 2025 제출 실패 (이미 저장된 PDF 1개)', warn.call_args.args[1])

    def test_all_success_deletes_list_file(self):
        self.app._submit.side_effect = lambda bot, name, rrn, items, submitted: submitted.append(('r', ''))
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / '명단.xlsx'
            source.write_bytes(b'x')
            info, warn = self.run_batch(source)
            self.assertFalse(source.exists())
        self.assertIn('명단 파일을 삭제했습니다', info.call_args.args[1])

    def test_batch_registration_failure_falls_back_to_one_by_one(self):
        self.app._submit.side_effect = lambda *a: None
        calls = []

        def register(xlsx):
            calls.append(xlsx)
            if len(calls) == 1 or len(calls) == 3:    # 일괄 등록 실패, 두 번째 사람도 실패
                raise RuntimeError('위임자 검증 실패')
        self.bot.register_delegate.side_effect = register
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / '명단.xlsx'
            source.write_bytes(b'x')
            info, warn = self.run_batch(source)
        self.assertEqual(len(calls), 4)                          # 일괄 1 + 한 명씩 3
        self.assertEqual([c.args[0] for c in self.bot.query_tax_items.call_args_list], ['가', '다'])
        self.assertIn('3행 나: 실패 - 위임자 등록: 위임자 검증 실패', warn.call_args.args[1])

    def test_stop_keeps_list_and_reports_unprocessed(self):
        def submit(bot, name, rrn, items, submitted):
            if name == '나':
                raise APP.StopRequested()
            submitted.append(('가-r', ''))
        self.app._submit.side_effect = submit
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / '명단.xlsx'
            source.write_bytes(b'x')
            info, warn = self.run_batch(source)
            self.assertTrue(source.exists())
        message = warn.call_args.args[1]
        self.assertIn('중지', message)
        self.assertIn('4행 다: 미처리', message)
        # 이미 낸 가의 신청은 출력하지 않고 멈추되, 재신청하지 말라고 신청번호와 함께 알린다.
        self.assertIn('2행 가: 중지 - 신청 1건(신청번호 가-r) 출력 전 중단 - 재신청하지 말고', message)
        self.bot.print_request.assert_not_called()
        self.assertEqual(self.bot.query_tax_items.call_count, 2)

    def test_registered_people_are_excluded_from_bulk_form_but_still_issued(self):
        self.app._submit.side_effect = lambda bot, name, rrn, items, submitted: submitted.append(('r', ''))
        self.bot.is_delegate_registered.side_effect = lambda name, rrn: name == '나'
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / '명단.xlsx'
            source.write_bytes(b'x')
            info, warn = self.run_batch(source)
            self.assertFalse(source.exists())
        self.make_rows.assert_called_once_with([('가', '000000-0000001'), ('다', '000000-0000003')])
        self.bot.register_delegate.assert_called_once()
        self.assertEqual([c.args[0] for c in self.bot.query_tax_items.call_args_list], ['가', '나', '다'])
        self.assertIn('완료 3명', info.call_args.args[1])

    def test_everyone_registered_skips_upload(self):
        self.app._submit.side_effect = lambda bot, name, rrn, items, submitted: submitted.append(('r', ''))
        self.bot.is_delegate_registered.return_value = True
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / '명단.xlsx'
            source.write_bytes(b'x')
            info, warn = self.run_batch(source)
        self.make_rows.assert_not_called()
        self.bot.register_delegate.assert_not_called()
        self.assertEqual(self.bot.query_tax_items.call_count, 3)

    def test_single_unregistered_person_failure_is_recorded_on_their_row(self):
        self.app._submit.side_effect = lambda *a: None
        self.bot.is_delegate_registered.side_effect = lambda name, rrn: name != '다'
        self.bot.register_delegate.side_effect = RuntimeError('위임자 검증 실패')
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / '명단.xlsx'
            source.write_bytes(b'x')
            info, warn = self.run_batch(source)
        self.assertEqual([c.args[0] for c in self.bot.query_tax_items.call_args_list], ['가', '나'])
        self.assertIn('4행 다: 실패 - 위임자 등록: 위임자 검증 실패', warn.call_args.args[1])
        self.bot.register_delegate.assert_called_once()        # 한 명뿐이면 한 명씩 재등록도 없다

    def test_lookup_failure_registers_as_before(self):
        self.app._submit.side_effect = lambda *a: None
        self.bot.is_delegate_registered.side_effect = RuntimeError('팝업 없음')
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / '명단.xlsx'
            source.write_bytes(b'x')
            self.run_batch(source)
        self.make_rows.assert_called_once_with([(p.name, p.rrn) for p in self.people])

    def test_login_is_checked_before_each_person(self):
        self.app._submit.side_effect = lambda *a: None
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / '명단.xlsx'
            source.write_bytes(b'x')
            self.run_batch(source)
        self.assertEqual(self.bot.ensure_logged_in.call_count, 3)

    def test_failed_relogin_stops_the_batch_instead_of_failing_each_person(self):
        # 다시 로그인하지 못하면 사람마다 로그인 대기를 반복하지 않고 전체를 멈춘다. 남은 사람은 미처리.
        self.app._submit.side_effect = lambda bot, name, rrn, items, submitted: submitted.append(('r', ''))
        self.bot.ensure_logged_in.side_effect = [None, RuntimeError('로그인 완료를 확인하지 못했습니다.')]
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / '명단.xlsx'
            source.write_bytes(b'x')
            info, warn = self.run_batch(source)
            self.assertTrue(source.exists())
        self.assertEqual(self.bot.ensure_logged_in.call_count, 2)      # 세 번째 사람은 시도조차 안 한다
        self.assertEqual(self.bot.query_tax_items.call_count, 1)
        info.assert_not_called()
        message = warn.call_args.args[1]
        self.assertIn('일괄 처리를 중단했습니다: 로그인 완료를 확인하지 못했습니다.', message)
        self.assertIn('2행 가: 중지 - 신청 1건', message)      # 낸 신청은 출력 못 하고 남는다
        self.assertIn('3행 나: 미처리', message)
        self.assertIn('4행 다: 미처리', message)


class HeadlessRunnerTests(unittest.TestCase):
    """AI 세션용 HeadlessRunner(결정 0014): 일괄 실행과 같은 순서로 신청을 먼저 다 내고 출력은 나중에 하며,
    select로 고른 항목만 발급한다."""

    def setUp(self):
        self.events = []
        self.bot = Mock()
        self.bot.is_delegate_registered.side_effect = lambda name, rrn: name != '나'
        self.items = {
            '가': [dict(year=2025, key='A1', 세목명='재산세(주택)', 과세대상='가 주택'),
                  dict(year=2025, key='A2', 세목명='자동차세 자동차', 과세대상='가 차')],
            '나': [dict(year=2025, key='B1', 세목명='주민세(개인분)', 과세대상='나')],
            '다': [dict(year=2024, key='C1', 세목명='재산세(토지)', 과세대상='다 토지')],
        }
        self.bot.query_tax_items.side_effect = lambda name, rrn, years, wait: list(self.items[name])
        self.issued = {}

        def issue_selected(selected):
            self.issued.setdefault(self.current, []).extend(it['key'] for it in selected)
        self.bot.issue_selected.side_effect = issue_selected

        def confirm_submission(name):
            self.events.append(f'신청 {name}')
            return f'{name}-r'
        self.bot.confirm_submission.side_effect = confirm_submission

        def print_request(request_id, name, label=''):
            self.events.append(f'출력 {request_id}')
            return Path(f'{name}.pdf')
        self.bot.print_request.side_effect = print_request

        def query(name, rrn, years, wait):
            self.current = name
            return list(self.items[name])
        self.bot.query_tax_items.side_effect = query
        self.logs = []

    def run_runner(self, select=None, *, do_issue=True):
        runner = APP.HeadlessRunner(self.logs.append, select=select)
        people = runner.make_people([('가', '0000000000001', [2025]),
                                     ('나', '000000-0000002', [2025]),
                                     ('다', '000000-0000003', [2024, 2024])])
        from wetax.credentials import CertCredentials, wrap_secret
        creds = CertCredentials(password=wrap_secret('synthetic-cert-pw'), cert_index=1, item_ref='cert', source='vault')
        with patch.object(APP, 'resolve_cert_credentials', return_value=creds), \
                patch.object(APP, 'open_vault_or_none', return_value=None), \
                patch.object(APP, 'WetaxBot', return_value=self.bot), \
                patch.object(APP.threading, 'Thread'), \
                patch.object(APP, 'make_delegate_excel_rows') as make_rows:
            make_rows.return_value = Mock()
            result = runner.run(people, do_issue=do_issue)
        self.make_rows = make_rows
        return result

    def test_submits_everyone_first_then_prints_only_selected_items(self):
        result = self.run_runner(select=lambda it: it['세목명'].startswith('재산세'))
        self.assertEqual(self.events, ['신청 가', '신청 다', '출력 가-r', '출력 다-r'])
        self.assertEqual(self.issued, {'가': ['A1'], '다': ['C1']})   # 자동차세·주민세는 발급하지 않는다
        self.assertEqual(result['results'], [(1, '가', '완료', 'PDF 1개'),
                                             (2, '나', '발급 없음', '조회된 과세내역 없음'),
                                             (3, '다', '완료', 'PDF 1개')])
        self.assertEqual(result['pdfs'], {'가': [Path('가.pdf')], '다': [Path('다.pdf')]})
        self.assertFalse(result['stopped'])
        self.assertIsNone(result['fatal'])
        self.bot.close.assert_called_once()
        self.assertNotIn('000000', ' '.join(map(str, self.logs)) + repr(result))   # 주민번호를 남기지 않는다

    def test_without_select_issues_everything_like_batch(self):
        self.run_runner()
        self.assertEqual(self.issued, {'가': ['A1', 'A2'], '나': ['B1'], '다': ['C1']})

    def test_registration_only_distinguishes_confirmed_and_requested_without_success_claim(self):
        result = self.run_runner(do_issue=False)
        self.assertEqual([row[2] for row in result['results']], ['완료', '등록 결과 미확인', '완료'])
        detail = result['results'][1][3]
        self.assertIn('요청됨', detail)
        self.assertIn('확인 전 재등록하지 마세요', detail)
        self.assertNotIn('브라우저', detail)
        self.assertEqual(result['exit_code'], 0)
        self.bot.register_delegate.assert_called_once()
        self.bot.query_tax_items.assert_not_called()
        self.bot.issue_selected.assert_not_called()
        self.bot.close.assert_called_once()

    def test_registers_only_people_not_yet_registered(self):
        self.run_runner()
        self.make_rows.assert_called_once()
        self.assertEqual([name for name, _ in self.make_rows.call_args.args[0]], ['나'])
        self.make_rows.return_value.unlink.assert_called_once()   # 임시 위임자 엑셀은 지운다

    def test_fatal_error_closes_browser_and_reports(self):
        self.bot.login.side_effect = RuntimeError('로그인 완료를 확인하지 못했습니다.')
        result = self.run_runner()
        self.assertEqual(result['fatal'], '로그인 완료를 확인하지 못했습니다.')
        self.assertEqual([r[2] for r in result['results']], ['미처리', '미처리', '미처리'])
        self.bot.close.assert_called_once()


class RegistrationPrecheckTests(unittest.TestCase):
    """등록 전에 위임자 목록을 읽어, 이미 등록된 고객은 등록을 건너뛴다."""

    def run_worker(self, app, bot):
        app.years = [2025]
        app._ensure_bot.return_value = bot
        with patch.object(APP.threading, 'Thread'):
            APP.App._worker(app, '테스트', '000000-0000000', '', 1, True, False)

    def test_registered_customer_is_not_registered_again(self):
        app, bot = Mock(), Mock()
        app._already_registered.return_value = True
        self.run_worker(app, bot)
        app._register_with_temporary_excel.assert_not_called()
        bot.query_tax_items.assert_not_called()

    def test_unregistered_customer_is_registered(self):
        app, bot = Mock(), Mock()
        app._already_registered.return_value = False
        self.run_worker(app, bot)
        app._register_with_temporary_excel.assert_called_once_with(bot, '테스트', '000000-0000000')

    def test_lookup_result_failure_and_stop(self):
        app, bot = Mock(), Mock()
        bot.is_delegate_registered.return_value = True
        self.assertTrue(APP.App._already_registered(app, bot, '테스트', '000000-0000000'))
        bot.is_delegate_registered.side_effect = RuntimeError('popup missing')
        self.assertFalse(APP.App._already_registered(app, bot, '테스트', '000000-0000000'))
        bot.is_delegate_registered.side_effect = APP.StopRequested()
        with self.assertRaises(APP.StopRequested):
            APP.App._already_registered(app, bot, '테스트', '000000-0000000')


class SessionAndCollectionTests(unittest.TestCase):
    def setUp(self):
        self.bot = APP.WetaxBot(Mock(), '', stop_event=threading.Event())
        self.bot.page = Mock()
        self.bot.login = Mock()

    def test_ensure_logged_in_only_logs_in_when_session_is_gone(self):
        self.bot.is_logged_in = Mock(return_value=True)
        self.bot.ensure_logged_in()
        self.bot.login.assert_not_called()
        self.bot.is_logged_in.return_value = False
        self.bot.ensure_logged_in()
        self.bot.login.assert_called_once()

    def test_item_seen_in_two_years_is_kept_once(self):
        self.bot.search_year = Mock(side_effect=[[dict(key='A'), dict(key='B')],
                                                 [dict(key='B'), dict(key='C')]])
        items = self.bot.collect_tax_items([2024, 2025])
        self.assertEqual([(i['key'], i['year']) for i in items], [('A', 2024), ('B', 2024), ('C', 2025)])


class VersionTests(unittest.TestCase):
    """버전은 APP_VERSION 하나로 관리하고, 창 제목과 매 실행의 첫 로그 줄에 나온다."""

    def test_version_is_shown_in_title_and_logged_at_job_start(self):
        self.assertRegex(APP.APP_VERSION, r'^v\d+\.\d+$')
        self.assertIn(APP.APP_VERSION, shared_app().title())
        app = Mock()                                   # 작업 큐·스레드는 건드리지 않고 로그만 본다
        APP.App._start_job(app, lambda: None, ())
        self.assertIn(APP.APP_VERSION, app.log.call_args_list[0].args[0])


class NativeModulePreloadTests(unittest.TestCase):
    def test_app_preloads_win32ui_on_main_thread(self):
        # 브라우저 스레드에서 win32ui 를 처음 import 하면 Python 전체가 죽을 수 있다.
        loaded_on = []
        real_import = __import__

        def spy(name, *args, **kwargs):
            if name == 'win32ui' and 'win32ui' not in sys.modules:
                loaded_on.append(threading.current_thread() is threading.main_thread())
            return real_import(name, *args, **kwargs)

        with patch('builtins.__import__', side_effect=spy):
            APP.preload_native_modules()
        self.assertIn('win32ui', sys.modules)
        self.assertTrue(all(loaded_on))

    def test_crash_log_is_written_under_program_folder(self):
        import faulthandler
        with tempfile.TemporaryDirectory() as tmp, patch.object(APP, 'BASE_DIR', Path(tmp)):
            handle = APP.enable_crash_log()
            try:
                self.assertTrue(faulthandler.is_enabled())
                self.assertTrue((Path(tmp) / 'logs' / 'crash.log').exists())
            finally:
                faulthandler.enable()   # 테스트 러너의 기본 출력으로 되돌린다
                handle.close()


class SelectionGuiTests(unittest.TestCase):
    def test_gui_returns_only_checked_item(self):
        root = shared_app()
        # win32ui 는 창을 만들 때 메인 스레드에서 미리 불린다
        self.assertEqual(_SHARED['preload_calls'], 1)
        items = [dict(year=y, key=str(y), 세목명='Test', 과세대상='Target',
                      관할='District', 부과년월='202501') for y in [2024, 2025]]
        results = []
        errors = []

        def walk(widget):
            for child in widget.winfo_children():
                yield child
                yield from walk(child)

        def worker():
            try:
                results.extend(root._choose_items(items))
            except Exception as exc:
                errors.append(exc)
            finally:
                root.after(0, root.quit)

        def choose():
            try:
                widgets = list(walk(root.selection_host))
                checks = [w for w in widgets if w.winfo_class() == 'Checkbutton']
                self.assertEqual(len(checks), 4)
                self.assertTrue(all(not root.getvar(w.cget('variable')) for w in checks))
                self.assertTrue(all(w.cget('background') == 'white' for w in checks))
                tables = [w for w in widgets if len(w.grid_slaves(row=0)) == 5]
                self.assertEqual(len(tables), 2)
                self.assertEqual([tables[0].grid_bbox(c, 0)[2] for c in range(5)],
                                 [tables[1].grid_bbox(c, 0)[2] for c in range(5)])
                checks[1].invoke()
                button = next(w for w in widgets if w.winfo_class() == 'TButton'
                              and w.cget('text') == '선택 항목 발급')
                button.invoke()
            except Exception as exc:
                errors.append(exc)
                root.stop_event.set()

        started = []
        root.after(0, lambda: started.append(start_tcl_thread(worker)))
        root.after(300, choose)
        timeout = root.after(5000, lambda: (errors.append(TimeoutError()),
                                          root.stop_event.set(), root.quit()))
        root.mainloop()
        root.after_cancel(timeout)
        thread, handle = started[0]
        join_tcl_thread(thread, handle)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(results, [items[0]])


class SelectAllGuiTests(unittest.TestCase):
    def test_select_all_checks_only_that_year(self):
        root = shared_app()
        items = [dict(year=y, key=f'{y}-{i}', 세목명='Test', 과세대상='Target',
                      관할='District', 부과년월='202501')
                 for y, n in [(2024, 2), (2025, 1)] for i in range(n)]
        results, errors = [], []

        def walk(widget):
            for child in widget.winfo_children():
                yield child
                yield from walk(child)

        def worker():
            try:
                results.extend(root._choose_items(items))
            except Exception as exc:
                errors.append(exc)
            finally:
                root.after(0, root.quit)

        def choose():
            try:
                widgets = list(walk(root.selection_host))
                select_all = [w for w in widgets if w.winfo_class() == 'Checkbutton'
                              and w.cget('text') == '전체 선택']
                self.assertEqual(len(select_all), 2)
                select_all[0].invoke()          # 2024년 전체 선택
                next(w for w in widgets if w.winfo_class() == 'TButton'
                     and w.cget('text') == '선택 항목 발급').invoke()
            except Exception as exc:
                errors.append(exc)
                root.stop_event.set()

        started = []
        root.after(0, lambda: started.append(start_tcl_thread(worker)))
        root.after(300, choose)
        timeout = root.after(5000, lambda: (errors.append(TimeoutError()),
                                          root.stop_event.set(), root.quit()))
        root.mainloop()
        root.after_cancel(timeout)
        thread, handle = started[0]
        join_tcl_thread(thread, handle)
        self.assertEqual(errors, [])
        self.assertEqual(results, items[:2])


if __name__ == '__main__':
    unittest.main()
