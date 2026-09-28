"""Offline regressions: never connect to Wetax or use real taxpayer data."""
import importlib.util
import threading
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


SOURCE = next(Path(__file__).resolve().parents[1].glob('*.py'))
SPEC = importlib.util.spec_from_file_location('wetax_under_test', SOURCE)
APP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(APP)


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


class TemporaryExcelTests(unittest.TestCase):
    def test_delete_failure_warns_without_hiding_registration_error(self):
        app = Mock()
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
            APP.App._worker(app, '테스트', '', '', 1)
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
                            APP.App._register_with_temporary_excel(Mock(), bot, '테스트', '')
                    else:
                        APP.App._register_with_temporary_excel(Mock(), bot, '테스트', '')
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
        app = Mock()
        app.years = [2025]
        app.stop_event = self.bot.stop_event
        app._choose_items.return_value = [{'key': 'A'}]
        self.bot.start = Mock()
        self.bot.login = Mock()
        self.bot.close = Mock()
        self.bot.issue_selected = Mock()
        self.bot.print_certificate = Mock(return_value=None)
        self.bot.ctx = Mock(pages=[])
        self.bot.open_target_search.side_effect = [RuntimeError('temporary'), None]
        app._ensure_bot.return_value = self.bot
        app._issue.side_effect = lambda *args: APP.App._issue(app, *args)
        with patch.object(APP.threading, 'Thread'):
            APP.App._worker(app, '테스트', '000000-0000000', '', 1)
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
            APP.App._worker(app, '테스트', '000000-0000000', '', 1)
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
        self.assertEqual((old.cert_password, old.cert_index), ('new-pw', 3))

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
        app, bot, pdfs = Mock(), Mock(), []
        bot.print_certificate.return_value = Path('one.pdf')
        APP.App._issue(app, bot, 'Test User', '000000-0000000', self.selected, pdfs)
        bot.issue_selected.assert_called_once_with(self.selected)
        bot.reopen_target_search.assert_not_called()
        self.assertEqual(pdfs, [Path('one.pdf')])

    def test_fallback_issues_each_year_on_a_fresh_screen(self):
        app, bot, pdfs = Mock(), Mock(), []
        bot.issue_selected.side_effect = [APP.SelectionNotRetained('lost'), None, None]
        bot.print_certificate.side_effect = lambda name, label='': Path(f'{label}.pdf')
        APP.App._issue(app, bot, 'Test User', '000000-0000000', self.selected, pdfs)
        self.assertEqual(bot.reopen_target_search.call_count, 2)
        self.assertEqual([c.args[0] for c in bot.issue_selected.call_args_list[1:]],
                         [[self.selected[0]], [self.selected[1]]])
        self.assertEqual(pdfs, [Path('2024년.pdf'), Path('2025년.pdf')])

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
            APP.App._worker(app, 'Test User', '000000-0000000', '', 1)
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
            <button id="btnSearchTxtDtcn">Search</button>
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

    def test_pdf_download_uses_new_request_popup(self):
        # Synthetic PDF bytes test transport and file handling, not legal certificate validity.
        data = b'%PDF-1.4\nsynthetic regression fixture\n%%EOF'
        history = '''<table><thead><tr><th>신청번호</th><th>납세자</th><th>출력</th></tr></thead>
            <tbody><tr><td>old</td><td>Test User</td><td>
            <button onclick="window.oldClicked=true">출력</button></td></tr>
            <tr><td>new</td><td>Test User</td><td>
            <button onclick="window.open('/wrapper')">출력</button></td></tr></tbody></table>'''

        def serve(route):
            url = route.request.url
            if url.endswith('/wrapper'):
                body = '<iframe src="/viewer.jsp"></iframe>'
            elif url.endswith('/viewer.jsp'):
                body = ('<script>window.PDFViewerApplication={pdfDocument:{getData:async()=>'
                        f'new Uint8Array({list(data)})' + '}};</script>')
            else:
                body = history
            route.fulfill(status=200, content_type='text/html; charset=utf-8', body=body)

        self.page.context.route('**/*', serve)
        self.page.goto('https://test.invalid/G010401M91')
        self.bot.ctx = self.page.context
        self.bot.application_ids_before = {'old'}
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(APP, 'OUT_DIR', Path(temp)):
                out = self.bot.print_certificate('Test User')
                self.assertEqual(out.read_bytes(), data)
        self.assertEqual(self.bot.submitted_request_id, 'new')
        self.assertIsNone(self.page.evaluate('window.oldClicked'))
        self.assertEqual(len(self.page.context.pages), 1)


class SelectionGuiTests(unittest.TestCase):
    def test_gui_returns_only_checked_item(self):
        with patch.object(APP, 'load_config', return_value={}):
            root = APP.App()
        root.withdraw()
        root.log = Mock()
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

        thread = threading.Thread(target=worker, daemon=True)
        root.after(0, thread.start)
        root.after(300, choose)
        timeout = root.after(5000, lambda: (errors.append(TimeoutError()),
                                          root.stop_event.set(), root.quit()))
        try:
            root.mainloop()
            root.after_cancel(timeout)
            thread.join(timeout=1)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(results, [items[0]])
        finally:
            root.destroy()


if __name__ == '__main__':
    unittest.main()
