"""공통 로그인 금고(jhvault) 연결, 이중 읽기, AI 원문 격리, 잠금 공유, 2CAPTCHA·GUI·CLI 회귀 시험.

모든 시험은 오프라인이며 tests/conftest.py 격리 가드 아래 임시 폴더에서만 실행된다.
실제 %LOCALAPPDATA%\\JHLoginVault, 실제 config.json, 실제 위택스·2CAPTCHA에 절대 접속하지 않는다.
"""

from __future__ import annotations

import importlib.util
import io
import json
import logging
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.conftest import assert_not_real_protected_path  # noqa: E402
from wetax import captcha, credentials as cred, headless  # noqa: E402

APP_SOURCE = next(REPO_ROOT.glob("지방세_v*.py"))
_APP_SPEC = importlib.util.spec_from_file_location("jibangse_vault_test_app", APP_SOURCE)
APP = importlib.util.module_from_spec(_APP_SPEC)
_APP_SPEC.loader.exec_module(APP)


# ----------------------------------------------------------------------------
# 환경 무관(리눅스 CI 포함) 인메모리 FakeVault (jhvault 계약과 동일)
# ----------------------------------------------------------------------------
class _FakeNotRegisteredError(Exception):
    pass


_FakeNotRegisteredError.__name__ = "NotRegisteredError"


class _FakeAuthBlockedError(Exception):
    pass


_FakeAuthBlockedError.__name__ = "AuthBlockedError"


class _FakeVaultItem:
    def __init__(self, item_ref: str, values: dict[str, str]) -> None:
        self.item_ref = item_ref
        self._values = dict(values)

    def text(self, field_name: str, default: str | None = None) -> str:
        if field_name in self._values:
            return str(self._values[field_name])
        if default is not None:
            return default
        raise KeyError(field_name)

    def secret(self, field_name: str):
        if field_name not in self._values:
            raise KeyError(field_name)
        return cred.wrap_secret(self._values[field_name])


class _FakeVault:
    """jhvault 미설치 CI 환경에서도 동일한 계약을 검증하기 위한 인메모리 금고."""

    def __init__(self, vault_dir: Path | None = None) -> None:
        self.vault_dir = vault_dir or Path(tempfile.gettempdir()) / "fake_vault"
        self._items: dict[str, dict[str, str]] = {}
        self._blocked: dict[str, bool] = {}
        self.login_reports: list[dict] = []
        self.open_calls: list[tuple[str, str]] = []

    def put(self, item_ref: str, values: dict[str, str], *, auth_blocked: bool = False) -> None:
        self._items[item_ref] = dict(values)
        self._blocked[item_ref] = auth_blocked

    def status(self, item_ref: str):
        registered = item_ref in self._items
        values = self._items.get(item_ref, {})
        name = values.get("cert_name", "")
        idx = values.get("cert_index", "")
        hint = f"{name} ({idx}번째)".strip() if (name and idx) else (name or (f"({idx}번째)" if idx else ""))
        return SimpleNamespace(
            item_ref=item_ref,
            registered=registered,
            auth_blocked=bool(self._blocked.get(item_ref, False)),
            corrupted=False,
            display_hint=hint,
            saved_at="2026-12-06T12:00:00+09:00" if registered else None,
            last_login_ok=None,
            last_login_reason=None,
        )

    def open(self, item_ref: str, *, consumer: str):
        self.open_calls.append((item_ref, consumer))
        if self._blocked.get(item_ref, False):
            raise _FakeAuthBlockedError(f"AUTH_BLOCKED {item_ref}")
        if item_ref not in self._items:
            raise _FakeNotRegisteredError(f"NEED_LOGIN {item_ref}")
        return _FakeVaultItem(item_ref, self._items[item_ref])

    def report_login(self, item_ref: str, *, ok: bool, consumer: str, reason: str = ""):
        self.login_reports.append(
            {"item_ref": item_ref, "ok": ok, "consumer": consumer, "reason": reason}
        )
        if not ok and reason == "auth_rejected":
            self._blocked[item_ref] = True
        return self.status(item_ref)


# ----------------------------------------------------------------------------
# 1. vault_link.py 원본 바이트 일치 및 격리 가드 시험
# ----------------------------------------------------------------------------
def test_vault_link_exists_and_matches_canonical_when_present():
    local_link = REPO_ROOT / "vault_link.py"
    assert local_link.is_file()

    candidates = [
        REPO_ROOT.parents[1] / "라이브러리" / "로그인금고" / "vault_link.py",
    ]
    link_mod = cred._load_vault_link_module()
    if link_mod is not None:
        pkg = link_mod.find_vault_package(start=REPO_ROOT)
        if pkg is not None:
            candidates.insert(0, pkg.parent / "vault_link.py")

    canonical = next((p for p in candidates if p.is_file()), None)
    if canonical is not None:
        assert local_link.read_bytes() == canonical.read_bytes()


def test_isolation_guard_blocks_real_vault_and_real_config():
    with pytest.raises(RuntimeError, match="config.json"):
        assert_not_real_protected_path(REPO_ROOT / "config.json")

    local_appdata = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    with pytest.raises(RuntimeError, match="JHLoginVault"):
        assert_not_real_protected_path(local_appdata / "JHLoginVault")
    with pytest.raises(RuntimeError, match="JHLoginVault"):
        assert_not_real_protected_path(local_appdata / "JHLoginVault" / "items" / "cert.jhv")

    with patch.object(APP, "CONFIG_PATH", REPO_ROOT / "config.json"), \
            patch.object(APP, "_validate_config_path", cred._validate_config_path):
        with pytest.raises(RuntimeError, match="config.json"):
            APP.load_config()
        with pytest.raises(RuntimeError, match="config.json"):
            APP.save_config({"year1": 2025})

    mod = cred.load_vault_module()
    if mod is not None:
        with pytest.raises(RuntimeError, match="JHLoginVault"):
            mod.open_vault(vault_dir=mod.default_vault_dir())


# ----------------------------------------------------------------------------
# 2. 공동인증서 이중 읽기(금고 cert 우선 / config.json 폴백 / AUTH_BLOCKED 차단)
# ----------------------------------------------------------------------------
def test_dual_read_prefers_vault_over_legacy_config():
    vault = _FakeVault()
    vault.put("cert", {"cert_name": "세무사인증서", "cert_index": "2", "password": "VAULT-SECRET-PW-99!"})
    legacy_cfg = {"cert_password": "enc:LEGACY-PW", "cert_index": 5}

    creds = cred.resolve_cert_credentials(
        "default",
        config_loader=lambda: legacy_cfg,
        unprotect_fn=lambda tok: tok.removeprefix("enc:"),
        vault=vault,
    )
    assert creds.source == "vault"
    assert creds.cert_index == 2
    assert creds.cert_name == "세무사인증서"
    assert creds.password.matches("VAULT-SECRET-PW-99!")
    assert str(creds.password) == "***"
    assert "VAULT-SECRET-PW-99!" not in repr(creds)
    assert "VAULT-SECRET-PW-99!" not in str(creds)


def test_dual_read_falls_back_to_legacy_config_without_deleting_it(tmp_path: Path):
    vault = _FakeVault()  # cert 미등록
    cfg_path = tmp_path / "config.json"
    cfg_data = {"cert_password": "enc:LEGACY-ONLY-PW-77!", "cert_index": 3, "year1": 2025}
    cfg_path.write_text(json.dumps(cfg_data, ensure_ascii=False), encoding="utf-8")
    before = cfg_path.read_bytes()

    creds = cred.resolve_cert_credentials(
        "default",
        config_loader=lambda: json.loads(cfg_path.read_text(encoding="utf-8")),
        unprotect_fn=lambda tok: tok.removeprefix("enc:"),
        vault=vault,
    )
    assert creds.source == "legacy_config"
    assert creds.cert_index == 3
    assert creds.password.matches("LEGACY-ONLY-PW-77!")
    assert str(creds.password) == "***"
    # 기존 config.json은 절대 삭제·수정하지 않는다.
    assert cfg_path.exists()
    assert cfg_path.read_bytes() == before


def test_dual_read_auth_blocked_never_falls_back_to_legacy_config():
    vault = _FakeVault()
    vault.put("cert", {"cert_index": "1", "password": "VAULT-PW"}, auth_blocked=True)
    legacy_cfg = {"cert_password": "enc:LEGACY-PW", "cert_index": 1}

    with pytest.raises(cred.CertAuthBlockedError) as exc_info:
        cred.resolve_cert_credentials(
            "default",
            config_loader=lambda: legacy_cfg,
            unprotect_fn=lambda tok: tok.removeprefix("enc:"),
            vault=vault,
        )
    assert exc_info.value.exit_code == cred.EXIT_AUTH_BLOCKED
    assert exc_info.value.protocol_line == "AUTH_BLOCKED cert"


def test_dual_read_raises_need_login_when_missing_everywhere():
    vault = _FakeVault()
    with pytest.raises(cred.CertNotRegisteredError) as exc_info:
        cred.resolve_cert_credentials(
            "default",
            config_loader=lambda: {},
            unprotect_fn=lambda tok: tok,
            vault=vault,
        )
    assert exc_info.value.exit_code == cred.EXIT_NEED_LOGIN
    assert exc_info.value.protocol_line == "NEED_LOGIN cert"


def test_real_jhvault_dual_read_and_lock_sharing(isolated_vault):
    """실제 jhvault 패키지가 있는 환경에서 암호화 저장→조회→auth_rejected→전자신고 잠금 공유까지 검증."""
    isolated_vault.save(
        "cert",
        {"cert_name": "공용인증서", "cert_index": "2", "password": "REAL-VAULT-CERT-PW!"},
        consumer="전자신고",
    )
    creds = cred.resolve_cert_credentials(
        "default",
        config_loader=lambda: {"cert_password": "enc:OLD", "cert_index": 9},
        unprotect_fn=lambda tok: tok,
        vault=isolated_vault,
    )
    assert creds.source == "vault"
    assert creds.cert_index == 2
    assert creds.password.matches("REAL-VAULT-CERT-PW!")
    assert "REAL-VAULT-CERT-PW!" not in repr(creds)

    # 지방세가 auth_rejected를 보고하면 전자신고 쪽에서도 AUTH_BLOCKED로 즉시 차단된다.
    cred.report_cert_login(ok=False, reason="auth_rejected", vault=isolated_vault)
    st = isolated_vault.status("cert")
    assert st.auth_blocked is True

    with pytest.raises(cred.CertAuthBlockedError):
        cred.resolve_cert_credentials("default", vault=isolated_vault)
    mod = cred.load_vault_module()
    with pytest.raises(mod.AuthBlockedError):
        isolated_vault.open("cert", consumer="전자신고")


# ----------------------------------------------------------------------------
# 3. HeadlessRunner AI 원문 격리 (비밀번호 인자 차단 + 내부 복호화 + 마스킹)
# ----------------------------------------------------------------------------
def test_headless_runner_rejects_password_arguments():
    runner = APP.HeadlessRunner(lambda _m: None)
    people = runner.make_people([("테스트", "850101-1234567", [2025])])

    with pytest.raises(TypeError, match="인증서 비밀번호는 인자로 받지 않습니다"):
        runner.run(people, "plaintext-pw")
    with pytest.raises(TypeError, match="인증서 비밀번호는 인자로 받지 않습니다"):
        runner.run(people, "plaintext-pw", 1)
    with pytest.raises(TypeError, match="인증서 비밀번호는 인자로 받지 않습니다"):
        runner.run(people, pw="plaintext-pw")
    with pytest.raises(TypeError, match="인증서 비밀번호는 인자로 받지 않습니다"):
        runner.run(people, password="plaintext-pw")
    with pytest.raises(TypeError, match="인증서 비밀번호는 인자로 받지 않습니다"):
        runner.run(people, cert_password="plaintext-pw")
    with pytest.raises(TypeError, match="인증서 비밀번호는 인자로 받지 않습니다"):
        headless.run_headless(people, pw="plaintext-pw")


def test_headless_runner_runs_without_password_arg_and_masks_all_outputs():
    secret_pw = "SuperSecretCertPw#2026!"
    fake_rrn = "850101-1234567"
    vault = _FakeVault()
    vault.put("cert", {"cert_index": "2", "password": secret_pw})

    logs: list[str] = []
    captured_bot_args: dict = {}

    class SpyBot:
        def __init__(self, log, cert_password, cert_index=1, stop_event=None, *, cert_item_ref="cert", vault=None):
            captured_bot_args["password_obj"] = cert_password
            captured_bot_args["cert_index"] = cert_index
            captured_bot_args["item_ref"] = cert_item_ref
            captured_bot_args["vault"] = vault
            self.log = log

        def start(self):
            pass

        def login(self):
            # 만약 로그에 비밀번호나 주민번호가 실수로 섞여도 마스킹되어야 한다.
            self.log(f"디버그 시도 password={secret_pw} rrn={fake_rrn}")
            assert captured_bot_args["password_obj"].use(lambda raw: raw == secret_pw)

        def is_delegate_registered(self, name, rrn):
            return True

        def ensure_logged_in(self):
            pass

        def query_tax_items(self, name, rrn, years, wait_captcha):
            return []

        def close(self):
            pass

    runner = APP.HeadlessRunner(logs.append, vault=vault)
    people = runner.make_people([("홍길동", fake_rrn, [2025])])

    with patch.object(APP, "WetaxBot", SpyBot), patch.object(APP.threading, "Thread"):
        result = runner.run(people)

    assert result["fatal"] is None
    assert result["exit_code"] == cred.EXIT_OK
    assert result["results"] == [(1, "홍길동", "발급 없음", "조회된 과세내역 없음")]
    assert captured_bot_args["cert_index"] == 2
    assert str(captured_bot_args["password_obj"]) == "***"
    assert repr(captured_bot_args["password_obj"]) == "Secret('***')"
    # 로그·결과 어디에도 비밀번호 원문과 주민등록번호가 남지 않는다.
    combined = "\n".join(logs) + "\n" + repr(result)
    assert secret_pw not in combined
    assert fake_rrn not in combined


def test_headless_runner_need_login_and_auth_blocked_stop_without_browser():
    vault = _FakeVault()
    logs: list[str] = []
    runner = APP.HeadlessRunner(logs.append, vault=vault)
    people = runner.make_people([("테스트", "850101-1234567", [2025])])

    with patch.object(APP, "WetaxBot") as bot_cls, patch.object(APP, "load_config", return_value={}):
        res_missing = runner.run(people)
    assert res_missing["fatal"] == "NEED_LOGIN cert"
    assert res_missing["exit_code"] == cred.EXIT_NEED_LOGIN
    bot_cls.assert_not_called()

    vault.put("cert", {"cert_index": "1", "password": "PW"}, auth_blocked=True)
    with patch.object(APP, "WetaxBot") as bot_cls:
        res_blocked = runner.run(people)
    assert res_blocked["fatal"] == "AUTH_BLOCKED cert"
    assert res_blocked["exit_code"] == cred.EXIT_AUTH_BLOCKED
    bot_cls.assert_not_called()


# ----------------------------------------------------------------------------
# 4. auth_rejected 탐지 → AUTH_BLOCKED 보고 및 재시도 차단
# ----------------------------------------------------------------------------
def test_wetax_bot_login_reports_auth_rejected_and_blocks_immediately():
    vault = _FakeVault()
    vault.put("cert", {"cert_index": "1", "password": "WrongCertPw!99"})
    logs: list[str] = []
    bot = APP.WetaxBot(logs.append, cred.wrap_secret("WrongCertPw!99"), 1, vault=vault)
    bot.page = Mock()
    bot.page.locator.return_value.count.return_value = 1
    bot.close_popups = Mock()
    bot.is_logged_in = Mock(return_value=False)
    bot._find_cert_rejection_window = Mock(return_value=None)

    def fake_fill():
        # 비밀번호 입력 후 위택스 경고 대화상자가 뜬 상황을 재현
        bot.last_dialog = "인증서 비밀번호가 올바르지 않습니다. (1/5회)"
        return True

    bot._fill_cert_dialog = Mock(side_effect=fake_fill)

    with patch.object(APP.time, "sleep") as mock_sleep:
        with pytest.raises(cred.CertAuthBlockedError) as exc_info:
            bot.login()

    assert exc_info.value.protocol_line == "AUTH_BLOCKED cert"
    # 첫 번째 확인에서 즉시 중단(3분 대기·재시도 없음)
    mock_sleep.assert_not_called()
    assert len(vault.login_reports) == 1
    assert vault.login_reports[0]["ok"] is False
    assert vault.login_reports[0]["reason"] == "auth_rejected"
    assert vault.status("cert").auth_blocked is True

    # 이미 AUTH_BLOCKED 상태이면 다음 login()은 비밀번호 입력을 시도조차 하지 않는다.
    bot._fill_cert_dialog.reset_mock()
    with pytest.raises(cred.CertAuthBlockedError):
        bot.login()
    bot._fill_cert_dialog.assert_not_called()
    assert "WrongCertPw!99" not in "\n".join(logs)


def test_wetax_bot_login_timeout_does_not_set_auth_blocked():
    vault = _FakeVault()
    vault.put("cert", {"cert_index": "1", "password": "ValidPw!1"})
    bot = APP.WetaxBot(lambda _m: None, cred.wrap_secret("ValidPw!1"), 1, vault=vault)
    bot.page = Mock()
    bot.page.locator.return_value.count.return_value = 1
    bot.close_popups = Mock()
    bot.is_logged_in = Mock(return_value=False)
    bot._fill_cert_dialog = Mock(return_value=True)
    bot._detect_cert_rejection = Mock(return_value=None)

    with patch.object(APP.time, "sleep"):
        with pytest.raises(RuntimeError, match="로그인 완료를 확인하지 못했습니다"):
            bot.login()

    assert vault.status("cert").auth_blocked is False
    assert vault.login_reports[-1]["reason"] == "timeout"


def test_cert_rejection_message_classifier():
    # 실제 거절 문구는 True
    assert cred.is_cert_rejection_message("비밀번호가 일치하지 않습니다")
    assert cred.is_cert_rejection_message("인증서 로그인에 실패하였습니다.")
    assert cred.is_cert_rejection_message("인증서 비밀번호가 올바르지 않습니다. (1/5회)")
    assert cred.is_cert_rejection_message("비밀번호가 틀렸습니다. (1회 오류)")
    assert cred.is_cert_rejection_message("인증서 암호가 일치하지 않습니다.")
    assert cred.is_cert_rejection_message("잘못된 인증서 비밀번호입니다.")
    assert cred.is_cert_rejection_message("비밀번호 오류입니다.")

    # 고정 안내 문구·무관한 문구는 반드시 False (오탐 방지)
    assert not cred.is_cert_rejection_message("암호는 5회까지 입력할 수 있습니다")
    assert not cred.is_cert_rejection_message("5회 오류 시 인증서가 잠깁니다")
    assert not cred.is_cert_rejection_message("비밀번호 변경 주기가 초과되었습니다")
    assert not cred.is_cert_rejection_message("공동인증서 비밀번호 5회 오류 해결 방법 - 메모장")
    assert not cred.is_cert_rejection_message("비밀번호 오류 시 인증서가 잠깁니다.")
    assert not cred.is_cert_rejection_message("인증서 비밀번호를 입력하세요.")
    assert not cred.is_cert_rejection_message("처리되었습니다.")


def test_cert_rejection_window_scopes_to_same_pid_and_post_submit_changes():
    """무관한 프로세스(메모장)와 클릭 전 고정 문구는 무시하고, 같은 PID의 신규 알림창·추가 문구만 감지한다."""
    from types import ModuleType

    windows: dict[int, dict] = {
        100: {
            "pid": 5000,
            "cls": "#32770",
            "title": "전자 서명 작성",
            "visible": True,
            "children": [
                (1001, "Static", "암호는 5회까지 입력할 수 있습니다"),
                (1002, "Static", "5회 오류 시 인증서가 잠깁니다"),
                (1003, "Edit", "비밀번호가 일치하지 않습니다"),  # Edit 입력칸은 읽지 않음
            ],
        },
        101: {
            "pid": 5000,
            "cls": "#32770",
            "title": "기존 보조 창",
            "visible": True,
            "children": [(1011, "Static", "비밀번호가 일치하지 않습니다")],  # 클릭 전부터 있던 창
        },
        200: {
            "pid": 9999,
            "cls": "Notepad",
            "title": "공동인증서 비밀번호 5회 오류 해결 방법 - 메모장",
            "visible": True,
            "children": [(2001, "Static", "비밀번호가 일치하지 않습니다.")],  # 무관한 프로세스
        },
        201: {
            "pid": 9999,
            "cls": "#32770",
            "title": "메모장 알림",
            "visible": True,
            "children": [(2011, "Static", "인증서 로그인에 실패하였습니다.")],  # 무관한 프로세스의 #32770
        },
    }

    fake_win32gui = ModuleType("win32gui")

    def _enum_windows(cb, acc):
        for h in list(windows.keys()):
            cb(h, acc)

    def _enum_children(hwnd, cb, acc):
        for child_hwnd, _cls, _text in windows[hwnd]["children"]:
            cb(child_hwnd, acc)

    def _child_lookup(hwnd):
        for w in windows.values():
            for ch, c_cls, c_txt in w["children"]:
                if ch == hwnd:
                    return c_cls, c_txt
        return "", ""

    fake_win32gui.EnumWindows = _enum_windows
    fake_win32gui.EnumChildWindows = _enum_children
    fake_win32gui.IsWindowVisible = lambda h: bool(windows[h]["visible"])
    fake_win32gui.GetWindowText = lambda h: windows[h]["title"] if h in windows else _child_lookup(h)[1]
    fake_win32gui.GetClassName = lambda h: windows[h]["cls"] if h in windows else _child_lookup(h)[0]
    fake_win32gui.GetWindowThreadProcessId = lambda h: (1, windows[h]["pid"])

    bot = APP.WetaxBot(lambda _m: None, cred.wrap_secret("Pw!1"), 1)

    with patch.dict(sys.modules, {"win32gui": fake_win32gui}):
        # 기준선(PID) 캡처 전에는 어떤 창도 오탐하지 않는다.
        assert bot._find_cert_rejection_window() is None

        # [확인] 클릭 직전 기준선 스냅샷 캡처
        bot._capture_cert_dialog_baseline(fake_win32gui, 100)
        # 무관한 프로세스(PID 9999 메모장·#32770), 기존 창(101), 기존 고정 안내 문구, Edit 칸 모두 무시
        assert bot._find_cert_rejection_window() is None

        # 1) 같은 프로세스(PID 5000)가 [확인] 클릭 이후 새로 띄운 거절 알림창(HWND 102)은 즉시 감지
        windows[102] = {
            "pid": 5000,
            "cls": "#32770",
            "title": "알림",
            "visible": True,
            "children": [(1021, "Static", "비밀번호가 일치하지 않습니다.")],
        }
        detected = bot._find_cert_rejection_window()
        assert detected is not None
        assert "비밀번호가 일치하지 않습니다" in detected

        # 2) 새 알림창 대신 인증서 창(HWND 100) 자체에 거절 문구가 새로 추가된 경우도 감지
        del windows[102]
        assert bot._find_cert_rejection_window() is None
        windows[100]["children"].append((1004, "Static", "인증서 로그인에 실패하였습니다."))
        detected_inline = bot._find_cert_rejection_window()
        assert detected_inline is not None
        assert "인증서 로그인에 실패하였습니다" in detected_inline


# ----------------------------------------------------------------------------
# 5. 2CAPTCHA API 키: 금고 twocaptcha 우선 / TWOCAPTCHA_API_KEY 환경변수 예비 / 로그 마스킹
# ----------------------------------------------------------------------------
def test_twocaptcha_prefers_vault_and_falls_back_to_env(monkeypatch: pytest.MonkeyPatch):
    vault = _FakeVault()
    vault.put("twocaptcha", {"api_key": "VAULT-2CAP-KEY-8888"})
    monkeypatch.setenv("TWOCAPTCHA_API_KEY", "ENV-2CAP-KEY-1111")

    method = captcha.TwoCaptchaMethod(vault=vault)
    assert str(method.api_key) == "***"
    assert method.api_key.matches("VAULT-2CAP-KEY-8888")

    # 금고에 twocaptcha가 없으면 환경변수 예비 사용
    empty_vault = _FakeVault()
    method_env = captcha.TwoCaptchaMethod(vault=empty_vault)
    assert str(method_env.api_key) == "***"
    assert method_env.api_key.matches("ENV-2CAP-KEY-1111")

    # 둘 다 없으면 미사용
    monkeypatch.delenv("TWOCAPTCHA_API_KEY", raising=False)
    method_none = captcha.TwoCaptchaMethod(vault=empty_vault)
    assert method_none.api_key is None
    assert method_none.is_available() is False


def test_twocaptcha_solve_masks_api_key_in_error_logs(caplog: pytest.LogCaptureFixture):
    secret_key = "SECRET-2CAP-KEY-999999"
    method = captcha.TwoCaptchaMethod(api_key=secret_key, timeout=5, retry=1)
    fake_req = Mock()
    fake_req.post.side_effect = RuntimeError(f"GET https://2captcha.com/api/upload?apikey={secret_key} failed")
    method.requests = fake_req

    with caplog.at_level(logging.ERROR, logger="wetax.captcha"):
        assert method.solve(b"not-an-image") is None

    # 실제 요청에는 원본 키가 전달되지만 로그에는 절대 남지 않는다.
    assert fake_req.post.call_args.kwargs["data"]["apikey"] == secret_key
    assert secret_key not in caplog.text
    assert "***" in caplog.text


# ----------------------------------------------------------------------------
# 6. GUI 금고 모드(상태 표시 · 카드 팝업 호출 · 비밀번호 칸 미노출)
# ----------------------------------------------------------------------------
def test_gui_vault_mode_run_and_card_popup():
    vault = _FakeVault()
    vault.put("cert", {"cert_name": "세무사", "cert_index": "3", "password": "GUI-VAULT-PW!"})

    app = Mock()
    app._using_vault_ui = True
    app._vault = vault
    app.cfg = {}
    app.cert_status_var = Mock()
    app.cert_status_label = Mock()
    app.name_var.get.return_value = "홍길동"
    app.rrn1_var.get.return_value = "850101"
    app.rrn2_var.get.return_value = "1234567"
    app.year1_var.get.return_value = "2025"
    app.year2_var.get.return_value = "2025"
    app.do_delegate_var.get.return_value = True
    app.do_issue_var.get.return_value = True
    app._refresh_cert_status.side_effect = lambda: APP.App._refresh_cert_status(app)
    app._resolve_gui_credentials.side_effect = lambda: APP.App._resolve_gui_credentials(app)

    status = APP.App._refresh_cert_status(app)
    assert status["registered"] is True
    assert "금고 등록됨" in app.cert_status_var.set.call_args.args[0]

    # [공동인증서 금고 설정] 버튼 → 비동기 스레드에서 별도 프로세스 card cert 호출 + 완료 후 상태 갱신
    app._cert_card_opening = False
    app.cert_vault_btn = Mock()
    done_evt = __import__("threading").Event()

    def _run_after(_delay, cb):
        cb()
        done_evt.set()

    app.after.side_effect = _run_after
    with patch.object(APP, "launch_cert_card", return_value=True) as launch_card:
        APP.App.on_open_cert_vault(app)
        assert done_evt.wait(timeout=3)
    launch_card.assert_called_once_with("cert", vault=vault)
    app.cert_vault_btn.configure.assert_any_call(state="disabled")
    app.cert_vault_btn.configure.assert_any_call(state="normal")
    assert app._cert_card_opening is False

    # [실행] → 금고에서 Secret으로 꺼내 _start_job 호출, config.json에 cert_password 미저장
    saved_cfgs: list[dict] = []
    with patch.object(APP, "save_config", side_effect=lambda c: saved_cfgs.append(dict(c))), \
            patch.object(APP.messagebox, "showwarning") as warn:
        APP.App.on_run(app)

    warn.assert_not_called()
    assert saved_cfgs and "cert_password" not in saved_cfgs[-1]
    fn, args = app._start_job.call_args.args
    assert fn == app._worker
    passed_pw, passed_idx = args[2], args[3]
    assert passed_idx == 3
    assert str(passed_pw) == "***"
    assert passed_pw.matches("GUI-VAULT-PW!")

    # 잠금 상태에서는 실행 차단 및 경고
    app._start_job.reset_mock()
    vault.report_login("cert", ok=False, reason="auth_rejected", consumer="전자신고")
    with patch.object(APP.messagebox, "showwarning") as warn:
        APP.App.on_run(app)
    warn.assert_called_once()
    app._start_job.assert_not_called()
    assert "AUTH_BLOCKED" in app.cert_status_var.set.call_args.args[0]


# ----------------------------------------------------------------------------
# 7. CLI 진입점 (py -3.12 -m wetax.headless status / run)
# ----------------------------------------------------------------------------
def test_headless_cli_status_and_run_exit_codes(tmp_path: Path):
    vault = _FakeVault()

    # 1) 미등록 → status 종료 코드 3 (NEED_LOGIN cert)
    out = io.StringIO()
    code = headless.run_cli(["status"], stdout=out, vault=vault, app_module=APP)
    assert code == cred.EXIT_NEED_LOGIN
    assert out.getvalue().strip() == "NEED_LOGIN cert"

    # 2) 등록됨 → status 종료 코드 0 (OK cert ...)
    vault.put("cert", {"cert_name": "세무사", "cert_index": "1", "password": "CLI-SECRET-PW!"})
    out = io.StringIO()
    code = headless.run_cli(["status"], stdout=out, vault=vault, app_module=APP)
    assert code == cred.EXIT_OK
    assert out.getvalue().strip().startswith("OK cert")
    assert "CLI-SECRET-PW!" not in out.getvalue()

    # 3) 잠김 → status 종료 코드 4 (AUTH_BLOCKED cert)
    vault.report_login("cert", ok=False, reason="auth_rejected", consumer="지방세")
    out = io.StringIO()
    code = headless.run_cli(["status"], stdout=out, vault=vault, app_module=APP)
    assert code == cred.EXIT_AUTH_BLOCKED
    assert out.getvalue().strip() == "AUTH_BLOCKED cert"

    # 4) 명단 엑셀로 run 호출 시 AUTH_BLOCKED → 코드 4, 브라우저 미실행
    from openpyxl import Workbook

    xlsx = tmp_path / "list.xlsx"
    wb = Workbook()
    wb.active.append(["이름", "주민등록번호", "시작연도", "끝연도"])
    wb.active.append(["홍길동", "850101-1234567", 2025, 2025])
    wb.save(xlsx)

    out, err = io.StringIO(), io.StringIO()
    with patch.object(APP, "WetaxBot") as bot_cls:
        code = headless.run_cli(["run", "--excel", str(xlsx)], stdout=out, stderr=err, vault=vault, app_module=APP)
    assert code == cred.EXIT_AUTH_BLOCKED
    assert out.getvalue().strip() == "AUTH_BLOCKED cert"
    assert "850101-1234567" not in (out.getvalue() + err.getvalue())
    assert "CLI-SECRET-PW!" not in (out.getvalue() + err.getvalue())
    bot_cls.assert_not_called()
