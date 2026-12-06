"""가짜 객체로 확인하는 앱 경로: 설정 파일, 인증서 창, 로그인, PDF 저장, 입력 처리.

위택스·인증서 창·Windows API에 실제로 접속하지 않는다. Playwright page, win32gui,
pywinauto, win32crypt, 메시지 창·파일 대화상자는 모두 이 파일의 가짜 객체로 대신한다.
이름·주민번호·비밀번호는 모두 합성값이다.
"""
import base64
import importlib.util
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

SOURCE = next(Path(__file__).resolve().parents[1].glob('지방세_v*.py'))
SPEC = importlib.util.spec_from_file_location('wetax_app_fakes', SOURCE)
APP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(APP)

FAKE_PW = 'pw!23-합성'


def make_bot(**kwargs):
    logs = []
    bot = APP.WetaxBot(logs.append, kwargs.pop('cert_password', FAKE_PW), **kwargs)
    return bot, logs


# ── 설정 파일·비밀번호 저장 형식 ───────────────────────────────────────
class ConfigFileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'config.json'
        patcher = patch.object(APP, 'CONFIG_PATH', self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_missing_file_gives_empty_config(self):
        self.assertEqual(APP.load_config(), {})

    def test_corrupt_file_gives_empty_config(self):
        self.path.write_text('{not json', encoding='utf-8')
        self.assertEqual(APP.load_config(), {})

    def test_save_then_load_round_trip_keeps_korean(self):
        cfg = {'year1': 2023, 'year2': 2025, 'cert_index': 2,
               'cert_password': 'dpapi:AAAA', '메모': '한글'}
        APP.save_config(cfg)
        text = self.path.read_text(encoding='utf-8')
        self.assertIn('한글', text)              # ensure_ascii=False
        self.assertEqual(APP.load_config(), cfg)

    def test_unprotect_formats(self):
        # 접두사 없는 예전 값은 그대로, b64:는 base64 해독
        self.assertEqual(APP._unprotect('plain'), 'plain')
        token = 'b64:' + base64.b64encode('비밀'.encode()).decode()
        self.assertEqual(APP._unprotect(token), '비밀')

    def test_dpapi_round_trip_with_fake_win32crypt(self):
        # 가짜 DPAPI: 앞에 표식만 붙였다 떼는 가역 변환. 형식(dpapi: + base64)과
        # 평문이 토큰에 그대로 드러나지 않는지만 확인한다.
        fake = ModuleType('win32crypt')
        fake.CryptProtectData = lambda data, *a: b'ENC' + data[::-1]
        fake.CryptUnprotectData = lambda raw, *a: ('wetax', raw[3:][::-1])
        with patch.dict(sys.modules, {'win32crypt': fake}):
            token = APP._protect(FAKE_PW)
            self.assertTrue(token.startswith('dpapi:'))
            self.assertNotIn(FAKE_PW, token)
            self.assertEqual(APP._unprotect(token), FAKE_PW)


# ── 인증서 창(전자 서명 작성) 처리 ─────────────────────────────────────
WM = SimpleNamespace(WM_SETTEXT=0x0C, WM_GETTEXTLENGTH=0x0E, WM_CHAR=0x102)


class FakeWin32Gui(ModuleType):
    """창 하나(전자 서명 작성)와 그 안의 Edit 하나를 흉내 낸다.

    drop_chars: WM_CHAR를 무시(IME 등으로 글자가 안 들어가는 상황)
    max_len   : Edit에 들어가는 최대 글자 수(입력 잘림 흉내)
    """

    def __init__(self, title='전자 서명 작성', drop_chars=False, max_len=None):
        super().__init__('win32gui')
        self.title = title
        self.drop_chars = drop_chars
        self.max_len = max_len
        self.text = 'old'
        self.messages = []

    def EnumWindows(self, callback, acc):
        callback(100, acc)

    def IsWindowVisible(self, hwnd):
        return True

    def GetWindowText(self, hwnd):
        return self.title

    def EnumChildWindows(self, hwnd, callback, acc):
        for child in (201, 202):
            callback(child, acc)

    def GetClassName(self, hwnd):
        return {201: 'Static', 202: 'Edit'}[hwnd]

    def SendMessage(self, hwnd, msg, wparam, lparam):
        self.messages.append((hwnd, msg))
        if msg == WM.WM_SETTEXT:
            self.text = str(lparam)[:self.max_len]
        elif msg == WM.WM_CHAR and not self.drop_chars:
            if self.max_len is None or len(self.text) < self.max_len:
                self.text += chr(wparam)
        elif msg == WM.WM_GETTEXTLENGTH:
            return len(self.text)
        return 0


class Control:
    def __init__(self, kind, text='', children=()):
        self.kind, self.text, self._children = kind, text, list(children)
        self.selected = self.invoked = False

    def friendly_class_name(self):
        return self.kind

    def window_text(self):
        return self.text

    def children(self):
        return self._children

    def select(self):
        self.selected = True

    def invoke(self):
        self.invoked = True


def cert_window(cert_count=3, with_list=True):
    items = [Control('ListItem', f'인증서{i}') for i in range(cert_count)]
    kids = [Control('Button', '확인'), Control('Button', '취소')]
    if with_list:
        kids.insert(0, Control('ListBox', children=items))
    return items, kids


def fake_modules(gui, kids):
    uia_wrapper = ModuleType('pywinauto.controls.uiawrapper')
    uia_wrapper.UIAWrapper = lambda info: SimpleNamespace(children=lambda: kids)
    uia_info = ModuleType('pywinauto.uia_element_info')
    uia_info.UIAElementInfo = lambda hwnd: hwnd
    con = ModuleType('win32con')
    con.__dict__.update(vars(WM))
    return {'win32con': con, 'win32gui': gui,
            'pywinauto': ModuleType('pywinauto'),
            'pywinauto.controls': ModuleType('pywinauto.controls'),
            'pywinauto.controls.uiawrapper': uia_wrapper,
            'pywinauto.uia_element_info': uia_info}


class CertDialogTests(unittest.TestCase):
    def run_dialog(self, gui, kids, timeout=1, **bot_kwargs):
        bot, logs = make_bot(**bot_kwargs)
        with patch.dict(sys.modules, fake_modules(gui, kids)):
            result = bot._fill_cert_dialog(timeout=timeout)
        # 비밀번호는 어떤 로그에도 남지 않아야 한다.
        self.assertFalse(any(FAKE_PW in line for line in logs), logs)
        return result, logs

    def test_selects_certificate_types_password_and_confirms(self):
        gui = FakeWin32Gui()
        items, kids = cert_window(3)
        ok, logs = self.run_dialog(gui, kids, cert_index=2)
        self.assertTrue(ok)
        self.assertEqual([item.selected for item in items], [False, True, False])
        self.assertEqual(gui.text, FAKE_PW)          # 처음 값을 비우고 한 글자씩
        self.assertTrue(kids[1].invoked)             # [확인]
        self.assertFalse(kids[2].invoked)            # [취소]는 누르지 않음
        self.assertIn('인증서 2번째 선택', logs)

    def test_index_beyond_list_selects_last(self):
        items, kids = cert_window(2)
        ok, logs = self.run_dialog(FakeWin32Gui(), kids, cert_index=5)
        self.assertTrue(ok)
        self.assertTrue(items[1].selected)
        self.assertTrue(any('2개뿐이라 2번째' in line for line in logs))

    def test_falls_back_to_settext_when_chars_dropped(self):
        gui = FakeWin32Gui(drop_chars=True)
        _items, kids = cert_window(1)
        ok, _logs = self.run_dialog(gui, kids)
        self.assertTrue(ok)
        self.assertEqual(gui.text, FAKE_PW)

    def test_truncated_password_is_not_confirmed(self):
        gui = FakeWin32Gui(max_len=3)
        _items, kids = cert_window(1)
        ok, logs = self.run_dialog(gui, kids)
        self.assertFalse(ok)
        self.assertFalse(kids[1].invoked)
        self.assertTrue(any('길이가 맞지 않' in line for line in logs))

    def test_empty_certificate_list(self):
        _items, kids = cert_window(0)
        ok, logs = self.run_dialog(FakeWin32Gui(), kids)
        self.assertFalse(ok)
        self.assertIn('인증서 목록이 비어 있습니다.', logs)

    def test_unexpected_window_structure_is_reported(self):
        _items, kids = cert_window(1, with_list=False)   # ListBox 없음
        ok, logs = self.run_dialog(FakeWin32Gui(), kids)
        self.assertFalse(ok)
        self.assertTrue(any('인증서 창 처리 오류' in line for line in logs))

    def test_no_window_until_timeout(self):
        _items, kids = cert_window(1)
        ok, _logs = self.run_dialog(FakeWin32Gui(title='다른 창'), kids, timeout=0)
        self.assertFalse(ok)

    def test_stop_ends_window_search(self):
        _items, kids = cert_window(1)
        stop = threading.Event()
        stop.set()
        started = time.monotonic()
        ok, _logs = self.run_dialog(FakeWin32Gui(), kids, timeout=30,
                                    stop_event=stop)
        self.assertFalse(ok)
        # 중지를 확인하고 바로 빠져나와야 한다(30초 창 대기를 쓰지 않음).
        self.assertLess(time.monotonic() - started, 2)

    def test_missing_packages(self):
        bot, logs = make_bot()
        with patch.dict(sys.modules, {'win32con': None}):
            self.assertFalse(bot._fill_cert_dialog(timeout=0))
        self.assertTrue(any('필요 패키지 없음' in line for line in logs))


# ── 로그인·세션 ────────────────────────────────────────────────────────
class LoginTests(unittest.TestCase):
    def setUp(self):
        self.bot, self.logs = make_bot()
        self.page = Mock()
        self.bot.page = self.page
        self.bot.close_popups = Mock()
        self.bot._fill_cert_dialog = Mock(return_value=True)
        sleep = patch.object(APP.time, 'sleep')
        sleep.start()
        self.addCleanup(sleep.stop)

    def visited(self):
        return [c.args[0] for c in self.page.goto.call_args_list]

    def test_already_logged_in_skips_login_page(self):
        self.bot.is_logged_in = Mock(return_value=True)
        self.bot.login()
        self.assertEqual(self.visited(), [APP.WETAX_MAIN])
        self.bot._fill_cert_dialog.assert_not_called()

    def test_cert_login_then_wait_until_logged_in(self):
        # 첫 확인(메인)은 미로그인, 대기 중 두 번 더 미로그인 뒤 로그인 완료
        self.bot.is_logged_in = Mock(side_effect=[False, False, False, True])
        cert_button = Mock()
        cert_button.count.return_value = 1
        self.page.locator.return_value = cert_button
        self.bot.login()
        self.assertEqual(self.visited(), [APP.WETAX_MAIN, APP.WETAX_LOGIN])
        self.page.locator.assert_any_call('#btnCertLogin')
        cert_button.click.assert_called_once()
        self.assertIn('로그인 완료', self.logs)

    def test_text_button_used_when_id_missing(self):
        self.bot.is_logged_in = Mock(side_effect=[False, True])
        self.bot._fill_cert_dialog.return_value = False
        by_id = Mock()
        by_id.count.return_value = 0
        by_text = Mock()
        self.page.locator.side_effect = lambda sel, **kw: by_id if sel == '#btnCertLogin' else by_text
        self.bot.login()
        by_text.filter.return_value.first.click.assert_called_once()
        self.assertTrue(any('직접 인증서 로그인' in line for line in self.logs))

    def test_login_timeout_raises(self):
        self.bot.is_logged_in = Mock(return_value=False)
        self.page.locator.return_value.count.return_value = 1
        with self.assertRaisesRegex(RuntimeError, '로그인 완료를 확인하지 못했습니다'):
            self.bot.login()
        # 메인 1회 + 대기 360회
        self.assertEqual(self.bot.is_logged_in.call_count, 361)

    def test_stop_during_login_wait(self):
        self.bot.is_logged_in = Mock(return_value=False)
        self.page.locator.return_value.count.return_value = 1
        stop = threading.Event()
        self.bot.stop_event = stop
        self.bot._fill_cert_dialog.side_effect = lambda: stop.set() or True
        with self.assertRaises(APP.StopRequested):
            self.bot.login()

    def test_ensure_logged_in_relogs_only_when_needed(self):
        self.bot.login = Mock()
        self.bot.is_logged_in = Mock(return_value=True)
        self.bot.ensure_logged_in()
        self.bot.login.assert_not_called()
        self.bot.is_logged_in.return_value = False
        self.bot.ensure_logged_in()
        self.bot.login.assert_called_once()

    def test_is_logged_in_false_on_error(self):
        self.page.locator.side_effect = RuntimeError('closed')
        self.assertFalse(APP.WetaxBot.is_logged_in(self.bot))


class BrowserAliveTests(unittest.TestCase):
    def test_reattaches_to_remaining_tab(self):
        bot, _ = make_bot()
        bot.page = Mock()
        bot.page.title.side_effect = RuntimeError('tab closed')
        closed, alive = Mock(), Mock()
        closed.is_closed.return_value = True
        alive.is_closed.return_value = False
        bot.ctx = SimpleNamespace(pages=[closed, alive])
        self.assertTrue(bot.is_alive())
        self.assertIs(bot.page, alive)
        alive.set_default_timeout.assert_called_once_with(20000)

    def test_no_tabs_left(self):
        bot, _ = make_bot()
        bot.page = Mock()
        bot.page.title.side_effect = RuntimeError('closed')
        bot.ctx = SimpleNamespace(pages=[])
        self.assertFalse(bot.is_alive())

    def test_close_stops_playwright_even_if_context_close_fails(self):
        bot, _ = make_bot()
        bot.ctx, bot.pw = Mock(), Mock()
        bot.ctx.close.side_effect = RuntimeError('already closed')
        with self.assertRaises(RuntimeError):
            bot.close()
        bot.pw.stop.assert_called_once()

    def test_dialog_is_logged_and_accepted(self):
        bot, logs = make_bot()
        dialog = Mock(message='처리되었습니다')
        bot._on_dialog(dialog)
        dialog.accept.assert_called_once()
        self.assertEqual(bot.last_dialog, '처리되었습니다')


# ── PDF 저장(print_certificate) 실패·대체 경로 ────────────────────────
PDF = b'%PDF-1.4\nsynthetic\n%%EOF'


class PopupContext:
    def __init__(self, popup):
        self.value = popup

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class PrintCertificateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        patcher = patch.object(APP, 'OUT_DIR', self.out)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.bot, self.logs = make_bot()
        self.page = Mock()
        self.page.url = 'https://test.invalid/G010401M91'
        self.opened = []
        self.page.evaluate.side_effect = (
            lambda script: list(self.opened) if '__opened ||' in script else None)
        self.bot.page = self.page
        self.bot.ctx = Mock()
        self.row = Mock()
        self.page.goto.side_effect = lambda url, **kw: setattr(self.page, 'url', url)
        self.bot._find_submitted_row = Mock(side_effect=lambda name: setattr(
            self.bot, 'submitted_request_id', 'new'))
        self.bot._wait_application_rows = Mock()
        self.bot._wait_request_completed = Mock()
        self.bot._request_row = Mock(return_value=self.row)
        self.popup = Mock()
        self.popup.frames = []
        self.popup.main_frame.evaluate.return_value = 0
        patcher = patch.object(APP, 'render_pdf', return_value=PDF)
        self.render_pdf = patcher.start()
        self.addCleanup(patcher.stop)

    def saved(self):
        return sorted(p.name for p in self.out.iterdir())

    def test_saves_pdf_with_label_in_name(self):
        self.page.expect_popup.return_value = PopupContext(self.popup)
        out = self.bot.print_certificate('홍길동', label='2025')
        self.assertEqual(out.read_bytes(), PDF)
        self.assertRegex(out.name, r'^지방세과세증명서_홍길동_2025_\d{8}_\d{6}\.pdf$')
        self.assertEqual(out.parent, self.out)
        self.row.locator.assert_called_with('button', has_text='출력')
        self.popup.close.assert_called_once()

    def test_navigates_to_history_page_first(self):
        self.page.url = 'https://test.invalid/other'
        self.page.expect_popup.return_value = PopupContext(self.popup)
        self.bot.print_certificate('홍길동')
        self.page.goto.assert_called_once_with(APP.WETAX_CERT_LIST,
                                               wait_until='domcontentloaded')
        self.bot._wait_request_completed.assert_called_once_with('new')
        self.bot._request_row.assert_called_once_with('new', '홍길동')

    def test_blocked_popup_uses_recorded_window_open_url(self):
        # 팝업 이벤트를 못 받았지만 window.open 호출 URL이 기록된 경우
        self.page.expect_popup.side_effect = TimeoutError('no popup')
        self.opened[:] = ['/first', '/wrapper']
        self.bot.ctx.new_page.return_value = self.popup
        out = self.bot.print_certificate('홍길동')
        self.popup.goto.assert_called_once_with('/wrapper', wait_until='domcontentloaded')
        self.assertEqual(out.read_bytes(), PDF)

    def test_no_popup_and_no_url_stops_without_file(self):
        self.page.expect_popup.side_effect = TimeoutError('no popup')
        with self.assertRaisesRegex(RuntimeError, '출력 창이 열리지 않았습니다'):
            self.bot.print_certificate('홍길동')
        self.assertEqual(self.saved(), [])

    def test_render_failure_closes_popup_without_saving(self):
        self.render_pdf.side_effect = APP.OfficialPrintError('인쇄 결과가 PDF 형식이 아닙니다.')
        self.page.expect_popup.return_value = PopupContext(self.popup)
        with self.assertRaisesRegex(RuntimeError, '인쇄 결과가 PDF 형식이 아닙니다'):
            self.bot.print_certificate('홍길동')
        self.assertEqual(self.saved(), [])
        self.popup.close.assert_called_once()

    def test_viewer_never_ready_times_out(self):
        from wetax.official_print import render_pdf
        self.render_pdf.side_effect = render_pdf
        self.page.expect_popup.return_value = PopupContext(self.popup)
        with self.assertRaisesRegex(RuntimeError, 'PDF 뷰어 또는 공식 프린터 버튼'):
            self.bot.print_certificate('홍길동')
        # 0.5초 × 120회 = 최대 60초 대기
        self.assertEqual(self.popup.wait_for_timeout.call_count, 120)
        self.assertEqual(self.saved(), [])

    def test_stop_during_viewer_wait(self):
        from wetax.official_print import render_pdf
        self.render_pdf.side_effect = render_pdf
        stop = threading.Event()
        self.bot.stop_event = stop
        self.popup.frames = []
        self.popup.wait_for_timeout.side_effect = lambda ms: stop.set()
        self.page.expect_popup.return_value = PopupContext(self.popup)
        with self.assertRaises(APP.StopRequested):
            self.bot.print_certificate('홍길동')
        self.assertEqual(self.saved(), [])


# ── 화면 입력 처리(버튼 핸들러를 가짜 App으로 호출) ────────────────────
def fake_vars(**values):
    app = Mock()
    for name, value in values.items():
        getattr(app, name).get.return_value = value
    return app


class BatchRunInputTests(unittest.TestCase):
    def setUp(self):
        self.app = fake_vars(pw_var=FAKE_PW, do_delegate_var=True, do_issue_var=True)
        self.app._cert_index.return_value = 1
        patches = {
            'warn': patch.object(APP.messagebox, 'showwarning'),
            'ask': patch.object(APP.messagebox, 'askyesno', return_value=True),
            'open': patch.object(APP.filedialog, 'askopenfilename',
                                 return_value='/tmp/명단.xlsx'),
            'read': patch.object(APP, 'read_batch_list'),
        }
        self.m = {k: p.start() for k, p in patches.items()}
        for p in patches.values():
            self.addCleanup(p.stop)
        self.people = [SimpleNamespace(row=2, name='가', rrn='000000-0000000',
                                       years=[2025])]
        self.m['read'].return_value = self.people

    def run_batch(self):
        APP.App.on_run_batch(self.app)

    def test_password_required(self):
        self.app.pw_var.get.return_value = ''
        self.run_batch()
        self.m['warn'].assert_called_once()
        self.m['open'].assert_not_called()

    def test_cancelled_file_dialog(self):
        self.m['open'].return_value = ''
        self.run_batch()
        self.m['read'].assert_not_called()
        self.app._start_job.assert_not_called()

    def test_list_errors_show_first_15(self):
        errors = [f'{i}행: 오류' for i in range(2, 22)]   # 20건
        self.m['read'].side_effect = APP.BatchListError(errors)
        self.run_batch()
        message = self.m['warn'].call_args.args[1]
        self.assertIn('2행: 오류', message)
        self.assertIn('16행: 오류', message)        # 15번째
        self.assertNotIn('17행: 오류', message)
        self.assertIn('... 외 5건', message)
        self.app._start_job.assert_not_called()

    def test_no_step_selected(self):
        self.app.do_delegate_var.get.return_value = False
        self.app.do_issue_var.get.return_value = False
        self.run_batch()
        self.assertIn('하나 이상', self.m['warn'].call_args.args[1])
        self.app._start_job.assert_not_called()

    def test_user_declines_confirmation(self):
        self.m['ask'].return_value = False
        self.run_batch()
        self.app._start_job.assert_not_called()

    def test_starts_batch_with_selected_steps(self):
        self.app.do_delegate_var.get.return_value = False
        self.run_batch()
        prompt = self.m['ask'].call_args.args[1]
        self.assertIn('1명에 대해 과세내역 전체 발급', prompt)
        self.assertNotIn('위임자 등록', prompt)
        self.app._store_settings.assert_called_once_with(FAKE_PW, 1)
        fn, args = self.app._start_job.call_args.args
        self.assertEqual(args, (self.people, Path('/tmp/명단.xlsx'), FAKE_PW, 1,
                                False, True))


class SettingsAndFolderTests(unittest.TestCase):
    def test_store_settings_without_saving_password(self):
        app = fake_vars(save_pw_var=False)
        app.cfg = {'cert_password': 'dpapi:old'}
        with patch.object(APP, 'save_config') as save:
            APP.App._store_settings(app, FAKE_PW, 3)
        self.assertEqual(save.call_args.args[0], {'cert_index': 3})

    def test_store_settings_saves_only_ciphertext(self):
        app = fake_vars(save_pw_var=True)
        app.cfg = {}
        with patch.object(APP, '_protect', return_value='dpapi:XYZ'), \
                patch.object(APP, 'save_config') as save:
            APP.App._store_settings(app, FAKE_PW, 1)
        saved = save.call_args.args[0]
        self.assertEqual(saved['cert_password'], 'dpapi:XYZ')
        self.assertNotIn(FAKE_PW, json.dumps(saved, ensure_ascii=False))

    def test_cert_index_parsing(self):
        for raw, expected in (('3', 3), ('0', 1), ('-2', 1), ('abc', 1), ('', 1)):
            with self.subTest(raw=raw):
                self.assertEqual(APP.App._cert_index(fake_vars(cert_idx_var=raw)),
                                 expected)

    def test_save_template_paths(self):
        app = Mock()
        with patch.object(APP.filedialog, 'asksaveasfilename', return_value=''), \
                patch.object(APP, 'make_template') as make:
            APP.App.on_save_template(app)
        make.assert_not_called()

        for error, needle in ((APP.BatchListError(['openpyxl 필요']), 'openpyxl 필요'),
                              (PermissionError('locked'), '저장할 수 없습니다')):
            with self.subTest(error=type(error).__name__), \
                    patch.object(APP.filedialog, 'asksaveasfilename', return_value='/x/a.xlsx'), \
                    patch.object(APP, 'make_template', side_effect=error), \
                    patch.object(APP.messagebox, 'showerror') as err:
                APP.App.on_save_template(app)
                self.assertIn(needle, err.call_args.args[1])

        # 저장은 됐지만 파일을 열 수 없으면 저장 위치만 안내
        with patch.object(APP.filedialog, 'asksaveasfilename', return_value='/x/a.xlsx'), \
                patch.object(APP, 'make_template'), \
                patch.object(APP.os, 'startfile', side_effect=OSError('no'), create=True), \
                patch.object(APP.messagebox, 'showinfo') as info:
            APP.App.on_save_template(app)
        self.assertIn('/x/a.xlsx', info.call_args.args[1])

    def test_open_output_reports_failure(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(APP, 'OUT_DIR', Path(tmp) / 'output'), \
                patch.object(APP.os, 'startfile', side_effect=OSError('denied'), create=True), \
                patch.object(APP.messagebox, 'showerror') as err:
            APP.App.on_open_output(Mock())
            self.assertTrue((Path(tmp) / 'output').is_dir())   # 폴더는 먼저 만든다
        self.assertIn('저장 폴더를 열 수 없습니다', err.call_args.args[1])


class RrnFieldTests(unittest.TestCase):
    """주민번호 앞·뒤 칸 자동 이동(값은 합성 숫자)."""

    def app(self, front, back=''):
        app = Mock()
        state = {'rrn1': front, 'rrn2': back}
        for key in ('rrn1', 'rrn2'):
            var = getattr(app, f'{key}_var')
            var.get.side_effect = lambda k=key: state[k]
            var.set.side_effect = lambda v, k=key: state.__setitem__(k, v)
        return app, state

    def test_overflow_moves_to_back_field(self):
        app, state = self.app('12345678', '9')
        APP.App._on_rrn1_change(app)
        self.assertEqual(state, {'rrn1': '123456', 'rrn2': '789'})
        app.rrn2.focus_set.assert_called_once()

    def test_six_digits_moves_focus(self):
        app, state = self.app('123456')
        APP.App._on_rrn1_change(app)
        self.assertEqual(state['rrn1'], '123456')
        app.rrn2.focus_set.assert_called_once()

    def test_short_front_keeps_focus(self):
        app, _ = self.app('123')
        APP.App._on_rrn1_change(app)
        app.rrn2.focus_set.assert_not_called()

    def test_back_field_limit_and_backspace(self):
        app, state = self.app('', '12345678')
        APP.App._on_rrn2_change(app)
        self.assertEqual(state['rrn2'], '1234567')
        app2, _ = self.app('123456', '')
        self.assertEqual(APP.App._on_rrn2_backspace(app2, None), 'break')
        app2.rrn1.focus_set.assert_called_once()
        app3, _ = self.app('123456', '1')
        self.assertIsNone(APP.App._on_rrn2_backspace(app3, None))



# ── 명단 파일 읽기·양식 저장의 오류 경로 ───────────────────────────────
class BatchFileErrorTests(unittest.TestCase):
    def setUp(self):
        import openpyxl  # noqa: F401  patch.dict 밖에서 미리 불러 둔다
        from wetax import batch
        self.batch = batch

    def test_unreadable_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / '명단.xlsx'
            path.write_bytes(b'not a zip file')
            with self.assertRaises(self.batch.BatchListError) as ctx:
                self.batch.read_batch_list(path)
            self.assertTrue(ctx.exception.errors[0].startswith('엑셀 파일을 열 수 없습니다'))
            self.assertEqual(path.read_bytes(), b'not a zip file')   # 파일을 건드리지 않음

    def test_missing_file(self):
        with self.assertRaises(self.batch.BatchListError):
            self.batch.read_batch_list('/nonexistent/명단.xlsx')

    def test_openpyxl_missing(self):
        with patch.dict(sys.modules, {'openpyxl': None}):
            with self.assertRaisesRegex(self.batch.BatchListError, 'openpyxl'):
                self.batch.read_batch_list('x.xlsx')
            with tempfile.TemporaryDirectory() as tmp:
                target = Path(tmp) / 'a.xlsx'
                with self.assertRaisesRegex(self.batch.BatchListError, 'openpyxl'):
                    self.batch.make_template(target)
                self.assertFalse(target.exists())


if __name__ == '__main__':
    unittest.main()
