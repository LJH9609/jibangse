# -*- coding: utf-8 -*-
"""
위택스 위임자 등록 / 지방세 과세증명서 발급 자동화 GUI

흐름
  1단계: 위택스 공동인증서 로그인
  2단계: 위임자등록서식.xlsx 에 이름/주민번호 입력 (나머지는 기본값)
  3단계: 위임 > 위임자 등록 > 세무사 > 서식 업로드 > 위임자 검증 > 동의 > 등록

실행:  python 지방세_v<버전>.py  (또는 더블클릭)
       또는 `지방세 실행.cmd` 더블클릭. 어떤 Python으로 띄우든 3.12로 자동으로 다시 실행한다
       (paddlepaddle이 아직 Python 3.14용 배포가 없어 CAPTCHA 자동 풀이는 3.12에서만
        동작한다). 저장소 .venv(uv로 만든 3.12) → 직접 설치한 3.12 순으로 찾고, 둘 다 없으면
        uv로 .venv를 만들고 requirements.txt를 설치한다. uv도 없으면 설치 방법을 안내하고 멈춘다.
필요:  requirements.txt (새 PC: py -m pip install uv 뒤 `지방세 실행.cmd`, docs/operations.md 참고)
"""
import base64
import json
import os
import queue
import re
import sys
import tempfile
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import font as tkfont
from tkinter import filedialog, messagebox, ttk
from urllib.parse import quote

# 3.12가 아닌 Python으로 실행됐으면 여기서 3.12로 다시 실행하고 끝난다(EXE는 해당 없음).
# 3.12가 없으면 uv로 저장소 .venv(3.12)를 만든다. 다른 코드(wetax.headless·시험)가 불러올 때는 하지 않는다.
from wetax.python_launcher import reexec_if_needed
if __name__ == "__main__":
    reexec_if_needed(__file__)

from wetax.captcha import warm_up_solver
from wetax.batch import BatchListError, Person, make_template, read_batch_list
from wetax.captcha_browser import solve_and_fill_captcha
from wetax.credentials import (
    CertAuthBlockedError,
    CertCredentialError,
    CertNotRegisteredError,
    EXIT_AUTH_BLOCKED,
    EXIT_ERROR,
    EXIT_NEED_LOGIN,
    EXIT_OK,
    _validate_config_path,
    ensure_cert_not_blocked,
    get_cert_status,
    is_cert_rejection_message,
    launch_cert_card,
    mask_text,
    open_vault_or_none,
    report_cert_login,
    resolve_cert_credentials,
    wrap_log_callback,
    wrap_secret,
)
from wetax.ime import sync_composition_font
from wetax.official_print import OfficialPrintError, PRINT_INIT_SCRIPT, render_pdf
from wetax.run_log import RunLog


BASE_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
# CAPTCHA 풀이에 쓴 마지막 캡처 이미지는 logs/captcha_debug_last.png 에 남는다
os.environ.setdefault("CAPTCHA_DEBUG_DIR", str(BASE_DIR / "logs"))
TEMPLATE_XLSX = BASE_DIR / "위임자등록서식.xlsx"
OUT_DIR = BASE_DIR / "output"
CONFIG_PATH = Path(os.environ["WETAX_CONFIG_PATH"]) if os.environ.get("WETAX_CONFIG_PATH") else (BASE_DIR / "config.json")
USER_DATA_DIR = BASE_DIR / ".browser_profile"
# 진행 기록 파일(logs/wetax_날짜.log). WETAX_LOG_DIR은 시험이 실제 기록에 섞이지 않게 하는 용도다.
RUN_LOG = RunLog(os.environ.get("WETAX_LOG_DIR") or BASE_DIR / "logs")

# 프로그램 버전. 동작이 바뀌는 변경을 main에 합칠 때 올리고(v1.0 → v1.1, 흐름이 크게 바뀌면 v2.0)
# 같은 이름으로 git 태그를 단다. 창 제목과 실행 로그 첫 줄에 나온다.
# 이 파일 이름도 같이 바꾼다(지방세_<APP_VERSION>.py, git mv). 다르면 테스트가 실패한다.
APP_VERSION = "v1.4"

WETAX_MAIN = "https://www.wetax.go.kr/main.do"
WETAX_LOGIN = "https://www.wetax.go.kr/login.do"
WETAX_DELEGATE = "https://www.wetax.go.kr/etq/taf/tai/i0201/I020102M01.do"
WETAX_CERT_APPLY = "https://www.wetax.go.kr/etq/etm/cti/G010301M91.do"   # 지방세 과세증명서 발급신청
WETAX_CERT_LIST = "https://www.wetax.go.kr/etq/etm/cti/G010401M91.do"    # 문서발급 신청내역
WETAX_RESULT_WAIT_SEC = 360     # 신청 후 민원상태 '완료'를 기다리는 최대 시간(위택스 안내: 5분 후 확인)
PRINT_RENDER_WAIT_SEC = 60
PRINT_CHECK_NEEDED = "신청 완료·출력 확인 필요"
# 화면 안내보다 덜 읽은 것으로 보이거나 건수를 확인하지 못한 사람. 발급은 했지만 빠진 항목이 있을 수 있어 완료로 세지 않는다.
COUNT_CHECK_NEEDED = "조회 건수 확인 필요"
COUNT_CHECK_GUIDE = ("그대로 다시 실행하면 이미 신청한 항목이 중복 신청될 수 있습니다. "
                     "위택스에서 빠진 항목이 있는지 확인하고 빠진 것만 신청하세요.")
# 일괄 처리: 출력하지 않은 신청이 이만큼 쌓이면 가장 먼저 낸 신청부터 출력한다. 신청내역 첫 화면에서
# 밀려나지 않게 하려는 한도다(위택스 신청내역 한 화면의 행 수는 미확인, 10행 이상으로 가정).
PENDING_PRINT_LIMIT = 5

# 과세내역 검색: 검색 요청의 응답을 이 시간까지 기다린다. 못 보면 예전처럼 고정 대기 후 표를 읽는다.
SEARCH_RESPONSE_TIMEOUT_MS = 15000
# 위임자 목록 검색: 발급 전 선택은 응답을 봤어도 이 시간까지 행을 기다린다(여기서 "없음"은 오류라
# 빨리 끝내 봐야 이득이 없다).
DELEGATE_SELECT_TIMEOUT_MS = 15000
# 등록 전 "이미 등록됐는지" 확인은 더 짧게 기다리고, 검색 응답을 본 뒤에는 ABSENT 시간 안에 행이 없으면
# "없음"으로 본다. 여기서 "없음"은 예전과 같은 등록 진행으로 이어질 뿐이라 짧아도 안전하다.
DELEGATE_LOOKUP_TIMEOUT_MS = 8000
DELEGATE_ABSENT_AFTER_RESPONSE_MS = 3000

# 전화/이메일/설정이유 기본값은 서식 3행(010-0000-0000 / dd@naver.com / 신고위임)을 그대로 사용


# ----------------------------------------------------------------------------
# 비밀번호 보안 저장 (Windows DPAPI)  -> config.json 에는 암호문만 저장됨
# ----------------------------------------------------------------------------
def _protect(text: str) -> str:
    """DPAPI 암호문을 돌려준다. 암호화할 수 없으면 예외를 올린다(평문 저장 금지)."""
    import win32crypt  # pywin32
    blob = win32crypt.CryptProtectData(text.encode("utf-8"), "wetax", None, None, None, 0)
    return "dpapi:" + base64.b64encode(blob).decode()


def _unprotect(token: str) -> str:
    """저장된 값을 복호화한다. 예전 버전이 남긴 b64:/접두사 없는 값도 읽는다."""
    if token.startswith("dpapi:"):
        import win32crypt
        raw = base64.b64decode(token[6:])
        return win32crypt.CryptUnprotectData(raw, None, None, None, 0)[1].decode("utf-8")
    if token.startswith("b64:"):
        return base64.b64decode(token[4:]).decode("utf-8")
    return token


def load_config() -> dict:
    path = _validate_config_path(CONFIG_PATH)
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_config(cfg: dict) -> None:
    path = _validate_config_path(CONFIG_PATH)
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


# ----------------------------------------------------------------------------
# 2단계: 엑셀 생성
# ----------------------------------------------------------------------------
def make_delegate_excel(name: str, rrn: str) -> Path:
    """한 사람용 위임자 등록 서식."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return _build_delegate_excel([(name, rrn)], f"위임자등록_{name}_{stamp}.xlsx")


def make_delegate_excel_rows(people) -> Path:
    """여러 사람용 위임자 등록 서식. people: [(이름, ######-#######), ...]"""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return _build_delegate_excel(people, f"위임자등록_일괄{len(people)}명_{stamp}.xlsx")


def _build_delegate_excel(people, file_name: str) -> Path:
    """
    원본 서식(xlsx=zip)을 그대로 복사하되, A3/B3 가 가리키는 sharedStrings 항목만
    첫 사람의 이름/주민번호로 교체한다. (openpyxl 로 재저장하면 inlineStr 로 바뀌어
    위택스에서 '엑셀 컬럼 규격에 맞지 않습니다' 오류가 남)
    둘째 사람부터는 3행을 그대로 복제한 행을 4행부터 붙이고, 이름/주민번호만 새
    sharedStrings 항목을 가리키게 한다. 전화/이메일/설정이유는 서식 기본값을 공유한다.
    """
    import zipfile
    from xml.sax.saxutils import escape

    if not people:
        raise ValueError("위임자 등록 대상이 없습니다.")
    if not TEMPLATE_XLSX.exists():
        raise FileNotFoundError(f"서식 파일이 없습니다: {TEMPLATE_XLSX}")
    OUT_DIR.mkdir(exist_ok=True)
    out = OUT_DIR / file_name
    name, rrn = people[0]

    with zipfile.ZipFile(TEMPLATE_XLSX) as zin:
        sheet = zin.read("xl/worksheets/sheet1.xml").decode("utf-8")
        sst = zin.read("xl/sharedStrings.xml").decode("utf-8")

        def sst_index(cell):
            m = re.search(r'<c r="%s"[^>]*t="s"[^>]*>\s*<v>(\d+)</v>' % cell, sheet)
            if not m:
                raise RuntimeError(f"서식의 {cell} 셀이 문자열 셀이 아닙니다. 원본 서식을 확인하세요.")
            return int(m.group(1))

        targets = {sst_index("A3"): name, sst_index("B3"): rrn}

        parts = re.split(r"(<si>.*?</si>)", sst, flags=re.S)
        idx = 0
        for i, part in enumerate(parts):
            if part.startswith("<si>"):
                if idx in targets:
                    parts[i] = "<si><t>%s</t></si>" % escape(targets[idx])
                idx += 1
        new_sst = "".join(parts)
        new_sheet = sheet

        if len(people) > 1:
            base = idx  # 기존 sharedStrings 항목 수 -> 새 항목 번호의 시작
            extra_si = []
            row3 = re.search(r'<row r="3"[^>]*>.*?</row>', sheet, flags=re.S).group(0)
            new_rows = []
            for n, (p_name, p_rrn) in enumerate(people[1:], start=4):
                a_idx, b_idx = base + len(extra_si), base + len(extra_si) + 1
                extra_si += ["<si><t>%s</t></si>" % escape(p_name), "<si><t>%s</t></si>" % escape(p_rrn)]
                row = row3.replace('<row r="3"', '<row r="%d"' % n, 1)
                row = re.sub(r'<c r="([A-Z]+)3"', lambda m: '<c r="%s%d"' % (m.group(1), n), row)
                row = re.sub(r'(<c r="A%d"[^>]*t="s"[^>]*>\s*<v>)\d+(</v>)' % n,
                             lambda m: m.group(1) + str(a_idx) + m.group(2), row)
                row = re.sub(r'(<c r="B%d"[^>]*t="s"[^>]*>\s*<v>)\d+(</v>)' % n,
                             lambda m: m.group(1) + str(b_idx) + m.group(2), row)
                new_rows.append(row)
            new_sheet = sheet.replace(row3, row3 + "".join(new_rows), 1)
            last = len(people) + 2
            new_sheet = re.sub(r'<dimension ref="A1:([A-Z]+)\d+"/>',
                               lambda m: '<dimension ref="A1:%s%d"/>' % (m.group(1), last), new_sheet, count=1)
            new_sst = new_sst.replace("</sst>", "".join(extra_si) + "</sst>")
            added = len(extra_si)
            new_sst = re.sub(r'(<sst[^>]*\bcount=")(\d+)(")',
                             lambda m: m.group(1) + str(int(m.group(2)) + added) + m.group(3), new_sst, count=1)
            new_sst = re.sub(r'(<sst[^>]*\buniqueCount=")(\d+)(")',
                             lambda m: m.group(1) + str(int(m.group(2)) + added) + m.group(3), new_sst, count=1)

        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "xl/sharedStrings.xml":
                    data = new_sst.encode("utf-8")
                elif item.filename == "xl/worksheets/sheet1.xml" and new_sheet is not sheet:
                    data = new_sheet.encode("utf-8")
                zout.writestr(item, data)
    return out


def normalize_rrn(rrn: str) -> str:
    digits = re.sub(r"\D", "", rrn)
    if len(digits) != 13:
        raise ValueError("주민등록번호는 숫자 13자리여야 합니다.")
    return f"{digits[:6]}-{digits[6:]}"


# ----------------------------------------------------------------------------
# 브라우저 자동화 (Playwright)
# ----------------------------------------------------------------------------
class StopRequested(Exception):
    pass


class SelectionNotRetained(RuntimeError):
    """위택스가 다른 연도를 검색하는 동안 앞 연도의 체크를 유지하지 않았다.
    아직 제출 전이므로 연도별로 따로 신청해야 한다."""


def count_check_note(bot) -> str:
    """방금 조회한 사람의 건수 의심 사유(없으면 빈 문자열)."""
    notes = getattr(bot, "count_check_notes", None)
    return ", ".join(notes.values()) if isinstance(notes, dict) else ""


class WetaxBot:
    def __init__(
        self,
        log,
        cert_password="",
        cert_index: int = 1,
        stop_event=None,
        *,
        cert_item_ref: str = "cert",
        vault=None,
    ):
        self.log = wrap_log_callback(log)
        self.stop_event = stop_event
        self._cert_password = wrap_secret(cert_password)
        self.cert_index = max(1, int(cert_index))
        self.cert_item_ref = cert_item_ref
        self._vault = vault
        self.pw = None
        self.ctx = None
        self._print_init_context = None
        self.page = None
        self.last_dialog = None
        self.application_ids_before = None
        self.submitted_request_id = None
        self._last_search_year = None     # 조회 팝업에서 마지막으로 검색한 연도(표 갱신 판정용)
        self.count_check_notes = {}       # 연도 -> 건수 의심 사유. 사람마다 조회를 시작할 때 비운다
        self._diag_logged = set()         # 실제 화면 확인용 진단 로그를 한 번만 남기기 위한 표시
        self._cert_dialog_hwnd = None
        self._cert_dialog_pid = None
        self._cert_pre_submit_hwnds: set[int] = set()
        self._cert_pre_submit_texts: set[str] = set()

    @property
    def cert_password(self):
        """비밀 원문을 노출하지 않는 불투명 Secret 핸들."""
        return self._cert_password

    @cert_password.setter
    def cert_password(self, value):
        self._cert_password = wrap_secret(value)

    # -- 공통 ---------------------------------------------------------------
    def start(self):
        from playwright.sync_api import sync_playwright

        self.pw = sync_playwright().start()
        USER_DATA_DIR.mkdir(exist_ok=True)
        # persistent context: 인증서 프로그램 권한/쿠키가 유지되어 재실행 시 편함
        opts = dict(headless=False, args=["--start-maximized"], no_viewport=True)
        try:
            # 설치된 크롬 사용 (인증서 모듈 호환)
            self.ctx = self.pw.chromium.launch_persistent_context(str(USER_DATA_DIR), channel="chrome", **opts)
        except Exception as e:
            self.log(f"크롬 실행 실패, 내장 크로미움으로 실행: {e}")
            self.ctx = self.pw.chromium.launch_persistent_context(str(USER_DATA_DIR), **opts)
        self._attach_page(self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page())

    def _attach_page(self, page):
        self.page = page
        self.page.set_default_timeout(20000)
        # confirm/alert 자동 확인
        self.page.on("dialog", self._on_dialog)

    def is_alive(self) -> bool:
        """이전 실행의 브라우저를 계속 쓸 수 있는지 확인한다.
        작업 탭이 닫혔으면 남은 탭으로 옮겨 붙는다."""
        try:
            # 왕복 호출을 해야 대기 중 쌓인 브라우저 이벤트(탭/창 닫힘)가 반영된다
            self.page.title()
            return True
        except Exception:
            pass
        try:
            pages = [p for p in self.ctx.pages if not p.is_closed()]
            if not pages:
                return False
            self._attach_page(pages[0])
            self.page.title()
            return True
        except Exception:
            return False

    def _on_dialog(self, d):
        self.last_dialog = d.message
        self.log(f"[대화상자] {d.message}")
        d.accept()

    def _stopped(self) -> bool:
        return bool(self.stop_event and self.stop_event.is_set())

    def check_stop(self):
        if self._stopped():
            raise StopRequested()

    def close(self):
        try:
            if self.ctx:
                self.ctx.close()
        finally:
            if self.pw:
                self.pw.stop()

    def close_popups(self):
        """'오늘 하루 그만보기' 류 팝업 닫기 (빠른 1회 처리)"""
        try:
            self.page.evaluate(r"""() => {
                const re = /오늘\s*하루\s*그만\s*보기/;
                for (const el of document.querySelectorAll('label, span, a, button')) {
                    if (re.test(el.textContent) && el.offsetParent !== null) el.click();
                }
                for (const el of document.querySelectorAll('a, button')) {
                    if (/^\s*닫기\s*$/.test(el.textContent) && el.offsetParent !== null) el.click();
                }
            }""")
        except Exception:
            pass

    def is_logged_in(self) -> bool:
        try:
            return self.page.locator("a", has_text="로그아웃").first.is_visible(timeout=300)
        except Exception:
            return False

    # -- 1단계 ---------------------------------------------------------------
    def _report_cert_login(self, *, ok: bool, reason: str = "") -> None:
        if self._vault is not None:
            report_cert_login(
                ok=ok,
                reason=reason,
                item_ref=self.cert_item_ref,
                vault=self._vault,
            )

    def _reset_cert_dialog_baseline(self) -> None:
        self._cert_dialog_hwnd = None
        self._cert_dialog_pid = None
        self._cert_pre_submit_hwnds = set()
        self._cert_pre_submit_texts = set()

    @staticmethod
    def _get_window_pid(win32gui, hwnd: int) -> int | None:
        """창 핸들의 소유 프로세스 ID(PID)를 조회한다. 확인할 수 없으면 None."""
        getter = getattr(win32gui, "GetWindowThreadProcessId", None)
        if callable(getter):
            try:
                res = getter(hwnd)
                pid = res[1] if isinstance(res, tuple) and len(res) >= 2 else int(res)
                return pid if pid > 0 else None
            except Exception:
                return None
        try:
            import win32process

            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            return pid if pid > 0 else None
        except Exception:
            return None

    @staticmethod
    def _collect_window_texts(win32gui, hwnd: int) -> list[str]:
        """창 제목과 정적 텍스트(Static·RichEdit20W)만 수집한다(Edit 입력칸은 읽지 않음)."""
        texts: list[str] = []
        try:
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if title:
                texts.append(title)
        except Exception:
            pass

        def _enum_child(child_hwnd, _c):
            try:
                c_cls = win32gui.GetClassName(child_hwnd)
                if c_cls in ("Static", "RichEdit20W"):
                    t = (win32gui.GetWindowText(child_hwnd) or "").strip()
                    if t:
                        texts.append(t)
            except Exception:
                pass

        try:
            win32gui.EnumChildWindows(hwnd, _enum_child, None)
        except Exception:
            pass
        return texts

    def _capture_cert_dialog_baseline(self, win32gui, hwnd: int) -> None:
        """[확인] 클릭 직전의 인증서 창 PID, 기존 창 목록, 기존 고정 안내 문구를 스냅샷으로 저장한다."""
        pid = self._get_window_pid(win32gui, hwnd)
        self._cert_dialog_hwnd = hwnd
        self._cert_dialog_pid = pid
        self._cert_pre_submit_texts = set(self._collect_window_texts(win32gui, hwnd))
        pre_hwnds: set[int] = {hwnd}
        if pid is not None:
            def _enum_pre(top_hwnd, _):
                try:
                    if win32gui.IsWindowVisible(top_hwnd) and self._get_window_pid(win32gui, top_hwnd) == pid:
                        pre_hwnds.add(top_hwnd)
                except Exception:
                    pass

            try:
                win32gui.EnumWindows(_enum_pre, None)
            except Exception:
                pass
        self._cert_pre_submit_hwnds = pre_hwnds

    def _find_cert_rejection_window(self) -> str | None:
        """인증서 창과 같은 프로세스가 [확인] 클릭 이후 새로 띄운 알림창·추가 문구에서만 거절을 탐지한다.

        무관한 프로세스(메모장 등)나 입력 전부터 있던 고정 안내 문구는 판별 대상에서 완전히 제외한다.
        """
        if self._cert_dialog_pid is None:
            return None
        try:
            import win32gui
        except ImportError:
            return None

        target_pid = self._cert_dialog_pid
        cert_hwnd = self._cert_dialog_hwnd
        pre_hwnds = self._cert_pre_submit_hwnds
        pre_texts = self._cert_pre_submit_texts
        found_msg: list[str] = []

        def _enum_top(hwnd, _):
            if found_msg:
                return
            try:
                if not win32gui.IsWindowVisible(hwnd):
                    return
                if self._get_window_pid(win32gui, hwnd) != target_pid:
                    return

                if hwnd == cert_hwnd:
                    # 인증서 창 자체는 [확인] 클릭 전 스냅샷에 없던 새로 추가된 글자만 검사한다.
                    current_texts = self._collect_window_texts(win32gui, hwnd)
                    added = [t for t in current_texts if t not in pre_texts]
                    if not added:
                        return
                    candidate = " ".join(added)
                elif hwnd not in pre_hwnds:
                    # 같은 프로세스가 [확인] 클릭 이후 새로 띄운 알림창(#32770 등)만 검사한다.
                    texts = self._collect_window_texts(win32gui, hwnd)
                    if not texts:
                        return
                    candidate = " ".join(texts)
                else:
                    return

                if is_cert_rejection_message(candidate):
                    found_msg.append(mask_text(candidate[:160]))
            except Exception:
                pass

        try:
            win32gui.EnumWindows(_enum_top, None)
        except Exception:
            return None
        return found_msg[0] if found_msg else None

    def _detect_cert_rejection(self) -> str | None:
        if is_cert_rejection_message(self.last_dialog):
            return mask_text(str(self.last_dialog)[:160])
        return self._find_cert_rejection_window()

    def login(self):
        page = self.page
        self.log("1단계: 위택스 접속")
        page.goto(WETAX_MAIN, wait_until="domcontentloaded")
        page.wait_for_timeout(500)
        self.close_popups()
        self.check_stop()

        if self.is_logged_in():
            self.log("이미 로그인되어 있습니다.")
            return

        if self._vault is not None:
            ensure_cert_not_blocked(self.cert_item_ref, vault=self._vault)

        page.goto(WETAX_LOGIN, wait_until="domcontentloaded")
        page.wait_for_timeout(500)
        self.close_popups()
        self.check_stop()

        # 공동인증서 버튼
        self.last_dialog = None
        self._reset_cert_dialog_baseline()
        self.log("공동인증서 로그인 선택")
        btn = page.locator("#btnCertLogin")
        if btn.count() == 0:
            btn = page.locator("a, button").filter(has_text=re.compile(r"공동\s*인증서")).first
        btn.click()

        # 인증서 창("전자 서명 작성", 별도 Windows 창)에 비밀번호 입력
        self.log("인증서 창 대기")
        auto_filled = self._fill_cert_dialog()
        if auto_filled:
            self.log("인증서 비밀번호 입력 후 확인")
        else:
            self.log("인증서 창을 자동으로 처리하지 못했습니다. 직접 인증서 로그인을 완료해 주세요.")

        # 로그인 완료 대기 (최대 3분)
        for _ in range(360):
            self.check_stop()
            if auto_filled:
                rejection = self._detect_cert_rejection()
                if rejection:
                    self._report_cert_login(ok=False, reason="auth_rejected")
                    raise CertAuthBlockedError(
                        self.cert_item_ref,
                        detail=(
                            f"인증서 비밀번호가 거절되었습니다({rejection}). "
                            "잠금 방지를 위해 추가 시도를 중단합니다. "
                            "로그인 금고에서 비밀번호를 바꿔 저장하거나, 비밀번호가 맞다면 카드 상단의 "
                            "「그대로 한 번 더 시도 (잠금 해제)」를 눌러 주세요."
                        ),
                    )
            if self.is_logged_in():
                self.log("로그인 완료")
                if auto_filled:
                    self._report_cert_login(ok=True, reason="login_ok")
                self.close_popups()
                return
            time.sleep(0.5)
        if auto_filled:
            self._report_cert_login(ok=False, reason="timeout")
        raise RuntimeError("로그인 완료를 확인하지 못했습니다.")

    def ensure_logged_in(self):
        """작업 탭을 메인 화면으로 옮겨 로그인 상태를 확인하고, 풀렸으면 다시 로그인한다.
        일괄 처리에서 사람 사이에 세션이 끊기면 그 뒤 전원이 실패하므로 사람마다 부른다."""
        page = self.page
        page.goto(WETAX_MAIN, wait_until="domcontentloaded")
        page.wait_for_timeout(300)
        self.close_popups()
        self.check_stop()
        if self.is_logged_in():
            return
        self.log("로그인이 풀려 있어 다시 로그인합니다.")
        self.login()

    def _fill_cert_dialog(self, timeout=30) -> bool:
        """'전자 서명 작성' 창 처리. 마우스/포커스를 빼앗지 않는다.
        - 인증서 선택: UIA SelectionItem
        - 암호 입력   : Win32 WM_CHAR (키 입력과 동일 경로, 포커스 불필요)
        - 확인 버튼   : UIA Invoke
        """
        try:
            import win32con
            import win32gui
            from pywinauto.controls.uiawrapper import UIAWrapper
            from pywinauto.uia_element_info import UIAElementInfo
        except ImportError as e:
            self.log(f"필요 패키지 없음({e}): pip install pywin32 pywinauto")
            return False

        # 1) 창 핸들을 빠르게 찾기 (EnumWindows 폴링)
        hwnd = None
        deadline = time.time() + timeout
        while time.time() < deadline and not self._stopped():
            found = []
            win32gui.EnumWindows(
                lambda h, acc: acc.append(h)
                if win32gui.IsWindowVisible(h) and "전자 서명 작성" in win32gui.GetWindowText(h) else None,
                found)
            if found:
                hwnd = found[0]
                break
            time.sleep(0.2)
        if hwnd is None:
            return False

        try:
            w = UIAWrapper(UIAElementInfo(hwnd))
            kids = w.children()

            # 2) 인증서 선택 (마우스 없이)
            lst = [c for c in kids if c.friendly_class_name() == "ListBox"][0]
            items = [c for c in lst.children() if c.friendly_class_name() == "ListItem"]
            if not items:
                self.log("인증서 목록이 비어 있습니다.")
                return False
            idx = min(self.cert_index, len(items)) - 1
            if idx != self.cert_index - 1:
                self.log(f"인증서가 {len(items)}개뿐이라 {idx + 1}번째를 선택합니다.")
            items[idx].select()
            self.log(f"인증서 {idx + 1}번째 선택")

            # 3) 암호 입력 (WM_CHAR, 포커스 불필요 — Secret.use() 안에서만 평문 사용)
            edits = []
            win32gui.EnumChildWindows(
                hwnd, lambda h, acc: acc.append(h) if win32gui.GetClassName(h) == "Edit" else None, edits)
            edit_hwnd = edits[0]

            def _enter_password(raw_pw: str) -> bool:
                win32gui.SendMessage(edit_hwnd, win32con.WM_SETTEXT, 0, "")
                for ch in raw_pw:
                    win32gui.SendMessage(edit_hwnd, win32con.WM_CHAR, ord(ch), 0)
                n = win32gui.SendMessage(edit_hwnd, win32con.WM_GETTEXTLENGTH, 0, 0)
                if n != len(raw_pw):
                    win32gui.SendMessage(edit_hwnd, win32con.WM_SETTEXT, 0, raw_pw)
                    n = win32gui.SendMessage(edit_hwnd, win32con.WM_GETTEXTLENGTH, 0, 0)
                return n == len(raw_pw)

            if not self._cert_password.use(_enter_password):
                self.log("암호 입력 길이가 맞지 않습니다. 직접 입력해 주세요.")
                return False

            # 4) 확인 (UIA Invoke) — 클릭 직전 창 스냅샷을 저장해 이후 새로 뜬 거절 알림만 감지한다.
            self._capture_cert_dialog_baseline(win32gui, hwnd)
            ok = [c for c in kids if c.friendly_class_name() == "Button" and c.window_text() == "확인"][0]
            ok.invoke()
            return True
        except Exception as e:
            self.log(f"인증서 창 처리 오류: {mask_text(e)}")
            return False

    # -- 3단계 ---------------------------------------------------------------
    def register_delegate(self, xlsx: Path):
        page = self.page
        self.log("3단계: 위임자 등록 페이지 이동")
        page.goto(WETAX_DELEGATE, wait_until="domcontentloaded")
        page.wait_for_timeout(500)
        self.close_popups()
        self.check_stop()

        self.log("수임인 구분: 세무사")
        page.select_option("#anmQlfcCd", "02")
        page.wait_for_timeout(500)

        self.log(f"서식 업로드: {xlsx.name}")
        page.set_input_files("#file_upload_0_", str(xlsx))
        page.wait_for_timeout(1000)

        self.check_stop()
        self.log("위임자 검증")
        self.last_dialog = None
        page.click("#btnVerifyDlgp")
        page.wait_for_timeout(3000)
        self.close_popups()

        # 검증 결과: 동의 체크박스가 나타나야 정상
        label = page.locator("label[for=divAttentionYn]")
        try:
            label.wait_for(state="visible", timeout=30000)
        except Exception:
            msg = self.last_dialog or "동의 항목이 나타나지 않았습니다."
            raise RuntimeError(f"위임자 검증 실패: {msg}")

        self.log("동의합니다 체크")
        cb = page.locator("#divAttentionYn")
        label.click()
        page.wait_for_timeout(500)
        if not cb.is_checked():
            page.evaluate("document.querySelector('#divAttentionYn').click()")
        if not cb.is_checked():
            raise RuntimeError("동의 체크에 실패했습니다.")

        self.check_stop()
        self.log("등록 클릭")
        page.click("#btnRegisterDlgp")
        page.wait_for_timeout(3000)
        self.close_popups()
        self.log("위임자 등록 요청됨 · 결과 미확인 (위택스 위임자 목록에서 결과를 확인하세요. 확인 전 재등록하지 마세요)")


    # -- 4단계 ---------------------------------------------------------------
    def _set_search_year(self, year: int):
        self.page.evaluate("""(y) => {
            for (const id of ['bgngTxyr', 'endTxyr']) {
                const e = document.getElementById(id);
                if (!e) throw new Error('과세연도 입력칸(#' + id + ')을 찾을 수 없습니다. '
                    + '위택스 화면이 바뀌었는지 확인해 주세요.');
                e.value = String(y);
                e.dispatchEvent(new Event('input', {bubbles: true}));
                e.dispatchEvent(new Event('change', {bubbles: true}));
            }
        }""", year)

    def _read_search_rows(self):
        """발급대상 조회 팝업의 결과 행 읽기: [{key, 세목명, 과세대상, 관할, 부과년월, checked}]"""
        return self.page.evaluate("""() =>
            Array.from(document.querySelectorAll('input[name=chkItem]')).map((c, i) => {
                const row = c.closest('tr');
                const data = window.jQuery ? window.jQuery(row).data('rowData') : null;
                if (row.closest('#popTxtDtcn') && !data?.txpmNo)
                    throw new Error('과세내역의 고유 납세번호를 확인할 수 없습니다.');
                const cells = Array.from(row.cells).slice(1)
                    .map(td => td.textContent.trim().replace(/\\s+/g, ' '));
                const key = data?.txpmNo ? 'txpm:' + String(data.txpmNo) : cells.join('|');
                return {idx: i, key, 세목명: cells[0] || '', 과세대상: cells[1] || '',
                        관할: cells[2] || '', 부과년월: cells[3] || '', checked: c.checked};
            })""")

    def _click_awaiting_response(self, click, pattern, timeout_ms):
        """click()을 실행하고, 요청 URL이나 본문이 pattern(정규식)에 맞는 XHR/fetch/문서 응답을
        기다린다. 돌려주는 값은 HTTP 상태코드. 시간 안에 못 보면 None(호출자가 고정 대기 등으로
        대신한다). 클릭 자체가 실패한 오류는 그대로 올린다."""
        from playwright.sync_api import TimeoutError as BrowserTimeout

        def matches(response):
            try:
                request = response.request
                if request.resource_type not in ("xhr", "fetch", "document"):
                    return False
                return bool(pattern.search(response.url) or pattern.search(request.post_data or ""))
            except Exception:
                return False

        clicked = False
        try:
            with self.page.expect_response(matches, timeout=timeout_ms) as info:
                click()
                clicked = True
            return info.value.status
        except BrowserTimeout:
            if not clicked:
                raise
            return None

    def _wait_until_visible(self, locator, timeout_ms) -> bool:
        """요소가 보일 때까지 0.25초 간격으로 기다린다(매 회 중지 확인)."""
        deadline = time.monotonic() + timeout_ms / 1000
        while True:
            self.check_stop()
            if locator.is_visible():
                return True
            if time.monotonic() >= deadline:
                return False
            self.page.wait_for_timeout(250)

    def _open_delegate_popup(self, name: str, rrn: str, timeout_ms: int,
                             absent_after_response_ms: int | None = None):
        """발급신청 화면에서 위임자 목록 팝업을 열고 이름+주민번호로 검색한다.
        (frame_locator, 일치하는 행 locator 또는 None)을 돌려준다. 읽기만 하고 아무것도 바꾸지 않는다.
        행은 timeout_ms 동안 기다린다. absent_after_response_ms를 주면(등록 전 확인) 검색 응답을 본 뒤
        그 시간 안에 행이 없을 때 "없음"으로 본다. 발급 전 선택은 주지 않는다(응답을 봤어도 끝까지 기다린다)."""
        page = self.page
        page.goto(WETAX_CERT_APPLY, wait_until="domcontentloaded")
        page.wait_for_timeout(800)
        self.close_popups()
        self.check_stop()

        self.log("납세자 조회 (위임자 목록)")
        page.click("#btnDlgpLst")
        fr = page.frame_locator("iframe[name=cmnPopup_dlgp]")
        fr.locator("#condDlgpNm").wait_for(state="visible", timeout=15000)
        fr.locator("#condDlgpNm").fill(name)
        d1, d2 = rrn.split("-")
        fr.locator("#condDlgpNoEnc1").fill(d1)
        fr.locator("#condDlgpNoEnc2").fill(d2)
        # 검색 요청(본문이나 주소에 이름이 들어간 요청)의 응답을 기다린다. 응답을 봤고 짧은 "없음"
        # 판정 시간이 주어졌으면 그 시간만, 그 밖에는 timeout_ms 동안 행이 그려지기를 기다린다.
        pattern = re.compile("|".join(re.escape(s) for s in (name, quote(name))))
        answered = self._click_awaiting_response(
            lambda: fr.locator("#btnDlgpSearch").click(), pattern,
            min(timeout_ms, 5000)) is not None
        wait_ms = timeout_ms
        if answered and absent_after_response_ms is not None:
            wait_ms = min(timeout_ms, absent_after_response_ms)
        row = self._wait_delegate_row(fr, name, d1, wait_ms)
        return fr, row

    def _wait_delegate_row(self, fr, name, d1, timeout_ms):
        """검색 전부터 DOM에 남아 있는 빈 템플릿 radio가 아니라, 이름 셀이 정확히 일치하고
        주민번호 앞자리가 있는 결과 행이 실제로 그려질 때까지 timeout_ms 동안 기다린다. 정확히
        일치하는 셀이 없으면 이름이 포함된 행(예전 방식)으로 대신한다. 시간 안에 행이 없으면
        목록에 없는 것으로 보고 None을 돌려준다."""
        # :text-is 는 공백을 정리한 뒤 셀 글자 전체가 이름과 같을 때만 맞는다(부분 일치 아님).
        exact = fr.locator("tr:has(td:text-is(%s))" % json.dumps(name, ensure_ascii=False)
                           ).filter(has_text=d1)
        loose = fr.locator("tr").filter(has_text=name).filter(has_text=d1)
        deadline = time.monotonic() + timeout_ms / 1000
        while True:
            self.check_stop()
            if exact.first.is_visible():
                return exact.first
            if loose.first.is_visible():
                self.page.wait_for_timeout(300)
                if exact.first.is_visible():
                    return exact.first
                self.log("이름이 정확히 일치하는 칸은 없어 이름이 포함된 행을 선택합니다.")
                return loose.first
            if time.monotonic() >= deadline:
                return None
            self.page.wait_for_timeout(250)

    def is_delegate_registered(self, name: str, rrn: str) -> bool:
        """위임자 목록(발급신청 화면의 납세자 조회 팝업)에서 이름+주민번호로 검색해 행이 있으면
        True. 읽기만 하므로 등록·제출이 생기지 않는다. 못 찾으면 False(등록 절차로 진행)."""
        self.log("위임 등록 여부 확인 (위임자 목록 검색)")
        _, row = self._open_delegate_popup(name, rrn, DELEGATE_LOOKUP_TIMEOUT_MS,
                                           DELEGATE_ABSENT_AFTER_RESPONSE_MS)
        return row is not None

    def open_target_search(self, name: str, rrn: str, wait_captcha):
        """발급신청 페이지 -> 납세자(위임자) 지정 -> 발급대상 조회 팝업 열기(방지문자는 사용자) -> 전국 선택"""
        page = self.page
        self.log("4단계: 과세증명서 발급신청 페이지 이동")
        self._last_search_year = None
        fr, selected_row = self._open_delegate_popup(name, rrn, DELEGATE_SELECT_TIMEOUT_MS)
        if selected_row is None:
            raise RuntimeError("위임자 목록에서 해당 납세자를 찾지 못했습니다. (위임 등록/동의 상태 확인)")

        selected_radio = selected_row.locator(
            "input[name=rdo_tbl_listDlgpUser]"
        ).first
        if selected_radio.count() == 0:
            raise RuntimeError(
                "일치하는 위임자 행에서 선택 버튼을 찾지 못했습니다."
            )

        # 위택스 표는 native radio를 숨기고 label/셀을 실제 클릭 영역으로 쓰므로
        # 보이는 label을 우선 클릭하고, 없으면 화면의 첫 번째(선택) 셀을 클릭한다.
        radio_id = selected_radio.get_attribute("id")
        label = selected_row.locator(f'label[for="{radio_id}"]') if radio_id else None
        if label is not None and label.count() and label.first.is_visible():
            label.first.click()
        else:
            selected_row.locator("td").first.click()

        # 위택스 이벤트 핸들러가 선택 상태를 갱신할 짧은 시간을 허용한다.
        for _ in range(10):
            self.check_stop()
            if selected_radio.is_checked():
                break
            page.wait_for_timeout(100)

        if not selected_radio.is_checked():
            raise RuntimeError(
                "위임자 행의 선택 표시를 눌렀지만 선택 상태가 반영되지 않았습니다."
            )

        select_button = fr.locator("#btnDlgpSelect:visible")
        select_button.wait_for(state="visible", timeout=5000)
        select_button.click()
        try:
            # 선택 팝업이 열린 상태에서 다음 버튼을 누르면 화면 뒤쪽만 조작하게 된다.
            # 반드시 팝업 종료를 확인한 뒤 발급대상 조회로 진행한다.
            page.locator("iframe[name=cmnPopup_dlgp]").wait_for(
                state="hidden", timeout=10000
            )
        except Exception:
            raise RuntimeError(
                "위임자 선택 창이 닫히지 않았습니다. 목록의 선택 칸과 [선택] 버튼을 확인해 주세요."
            )
        self.check_stop()

        self.log("발급대상 조회")
        page.click("#btnTxtDtcn")
        ctpv = page.locator("#ctpv")
        # 팝업이 단지 늦게 열리는 경우를 CAPTCHA로 오판하지 않도록 3초까지 지켜본다.
        if not self._wait_until_visible(ctpv, 3000):
            self.log("자동입력 방지문자 감지됨 - 자동 풀이를 시도합니다.")
            solved = False
            try:
                solved = solve_and_fill_captcha(
                    page, lambda: ctpv.is_visible(),
                    log=self.log, check_stop=self.check_stop,
                )
            except StopRequested:
                raise
            except Exception as e:
                self.log(f"CAPTCHA 자동 풀이 오류: {e}")
            if not solved:
                self.log("자동 풀이에 실패했습니다. 브라우저에서 직접 입력해 주세요.")
                wait_captcha()
                for _ in range(600):   # 최대 5분
                    self.check_stop()
                    if ctpv.is_visible():
                        break
                    time.sleep(0.5)
                else:
                    raise RuntimeError("발급대상 조회 팝업이 열리지 않았습니다.")

        self.log("관할자치단체: 전국 / 세목: 전체")
        page.select_option("#ctpv", "99999")
        page.wait_for_timeout(800)
        self._select_all_tax_kinds()

    def _select_all_tax_kinds(self, timeout_ms=10000):
        """세목 '전체 선택'을 켜고 실제로 켜졌는지 확인한다. 확인되지 않으면 일부 세목만 조회되어
        항목이 조용히 빠질 수 있으므로 멈춘다(조회 단계라 재시도 대상)."""
        from playwright.sync_api import TimeoutError as BrowserTimeout

        select_all = self.page.locator("#ms-selectall")
        try:
            select_all.wait_for(state="attached", timeout=timeout_ms)
        except BrowserTimeout:
            raise RuntimeError("세목 전체 선택 칸(#ms-selectall)을 찾지 못했습니다. 위택스 화면을 확인해 주세요.")
        self.page.evaluate("""() => {
            const all = document.querySelector('#ms-selectall');
            if (all && !all.checked) all.click();
        }""")
        self.page.wait_for_timeout(500)
        if not select_all.is_checked():
            raise RuntimeError("세목 전체 선택이 반영되지 않았습니다. 화면에서 세목 목록을 확인해 주세요.")

    def search_year(self, year: int):
        """팝업에서 단일 연도(y~y)로 검색 후 결과 행 반환.
        고정 시간 대기가 아니라 (1) 검색 요청의 응답을 보고 (2) 표가 두 번 연속 같게 읽힐 때까지
        기다린 뒤 읽는다. 다른 연도를 검색했는데 표가 그대로이면 멈춘다(이전 연도 행을 이번
        연도 결과로 잘못 붙이지 않기 위해서). 0건은 정상 결과다."""
        self.check_stop()
        self._set_search_year(year)
        before = self._mark_search_rows()
        self.last_dialog = None
        pattern = re.compile(r"(?<!\d)%d(?!\d)" % year)
        status = self._click_awaiting_response(
            lambda: self.page.click("#btnSearchTxtDtcn"), pattern, SEARCH_RESPONSE_TIMEOUT_MS)
        if status is None:
            self.log(f"{year}년 검색 응답을 감지하지 못해 고정 대기 후 표를 읽습니다.")
            self.page.wait_for_timeout(2500)
        elif status >= 400:
            raise RuntimeError(f"{year}년 검색 요청이 실패했습니다 (HTTP {status}). 잠시 후 다시 조회해 주세요.")
        rows = self._settle_search_rows()
        keys = [r["key"] for r in rows]
        if (before and keys == before and self._last_search_year not in (None, year)
                and self._stale_rows_remain()):
            note = f" (위택스 안내: {self.last_dialog})" if self.last_dialog else ""
            raise RuntimeError(
                f"{year}년 검색 결과가 갱신되지 않아 {self._last_search_year}년 결과를 읽을 뻔했습니다."
                f"{note} 다시 조회해 주세요.")
        self._last_search_year = year
        self._log_search_diagnostics(year, rows)
        self.log(f"{year}년 조회 결과 {len(rows)}건")
        return rows

    def _mark_search_rows(self):
        """지금 표에 있는 결과 행에 표시를 남기고 그 키 목록을 돌려준다.
        검색 뒤에도 표시가 남아 있고 키가 같으면 표가 갱신되지 않은 것이다."""
        try:
            keys = [r["key"] for r in self._read_search_rows()]
        except Exception:
            keys = []
        self.page.evaluate("""() => {
            for (const c of document.querySelectorAll('input[name=chkItem]')) {
                const row = c.closest('tr');
                if (row) row.setAttribute('data-wetax-stale', '1');
            }
        }""")
        return keys

    def _stale_rows_remain(self) -> bool:
        return bool(self.page.evaluate(
            "() => !!document.querySelector('tr[data-wetax-stale] input[name=chkItem]')"))

    def _settle_search_rows(self, timeout_ms=5000):
        """결과 표가 두 번 연속(0.3초 간격) 같게 읽힐 때까지 기다린 뒤 돌려준다.
        그리는 도중의 반쪽짜리 표를 읽지 않기 위해서다."""
        from playwright.sync_api import Error as BrowserError

        deadline = time.monotonic() + timeout_ms / 1000
        last_keys, last_error = None, None
        while True:
            self.check_stop()
            rows = None
            try:
                rows = self._read_search_rows()
            except BrowserError as exc:          # 행 데이터가 아직 안 붙은 상태 등
                last_error = exc
            if rows is not None:
                keys = [r["key"] for r in rows]
                if keys == last_keys:
                    return rows
                last_keys = keys
            if time.monotonic() >= deadline:
                if rows is None and last_error is not None:
                    raise last_error
                raise RuntimeError("검색 결과 표가 계속 바뀌어 읽지 못했습니다. 다시 조회해 주세요.")
            self.page.wait_for_timeout(300)

    def _log_search_diagnostics(self, year, rows):
        """실제 위택스 화면으로만 확인할 수 있는 사실을 로그에 남긴다(값은 남기지 않는다).
        - 행 데이터의 항목 이름: 연도 항목이 있으면 범위 검색 1회로 바꿀 수 있다.
        - '총 N건' 문구, 읽은 행 수, 쪽 나눔 요소: 한 페이지만 읽고 있는지 확인.
        덜 읽은 것으로 보이거나 확인 자체를 못 하면 count_check_notes에 적어 그 사람 결과를
        「조회 건수 확인 필요」로 만든다. '총 N건'이 있으면 그 수로만 판단하고(쪽 나눔 요소는 한 쪽짜리
        결과에도 늘 있을 수 있다), 없을 때만 2쪽 이상이나 다음 쪽이 실제로 있는지 본다."""
        try:
            info = self.page.evaluate("""() => {
                const first = document.querySelector('input[name=chkItem]');
                const row = first && first.closest('tr');
                const data = row && window.jQuery ? window.jQuery(row).data('rowData') : null;
                const pop = document.querySelector('#popTxtDtcn');
                const text = pop ? (pop.innerText || '').replace(/\\s+/g, ' ') : '';
                const total = text.match(/총\\s*([\\d,]+)\\s*건/);
                const boxes = pop ? Array.from(pop.querySelectorAll(
                    '[class*=paging], [class*=pagination], [class*=pager], [id*=paging], [id*=pagination]')) : [];
                const shown = el => el.getClientRects().length > 0;
                // 보이는 쪽 번호가 2 이상("1/3" 꼴 포함). 한 쪽 행 수를 고르는 select의 숫자는 쪽 번호가 아니다.
                const hasLaterNumber = box => {
                    const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
                    while (walker.nextNode()) {
                        const parent = walker.currentNode.parentElement;
                        if (parent.closest('select, script, style') || !shown(parent)) continue;
                        const numbers = walker.currentNode.data.split(/[\\s\\/|]+/).filter(t => /^\\d+$/.test(t));
                        if (numbers.some(n => Number(n) >= 2)) return true;
                    }
                    return false;
                };
                // 누를 수 있는 [다음]. 이동할 쪽이 적혀 있으면 2쪽 이상일 때만 다음 쪽이 있는 것으로 본다.
                const hasNext = box => Array.from(box.querySelectorAll('a, button, [role=button]')).some(el => {
                    const img = el.querySelector('img');
                    const label = [el.textContent, el.title, el.getAttribute('aria-label'), el.className,
                                   img && img.alt].join(' ');
                    if (!/다음|next/i.test(label) || !shown(el)) return false;
                    if (el.closest('[disabled], [aria-disabled=true], .disabled')) return false;
                    const move = [el.getAttribute('onclick'), el.getAttribute('href')].join(' ');
                    const target = el.dataset.page || (move.match(/page\\w*=(\\d+)/i)
                                                       || move.match(/\\(\\s*['"]?(\\d+)/) || [])[1];
                    return !target || !(Number(target) < 2);
                });
                return {keys: data ? Object.keys(data) : [], total: total ? total[1] : null,
                        paging: boxes.length > 0, more: boxes.some(box => hasLaterNumber(box) || hasNext(box))};
            }""")
            total = int(info["total"].replace(",", "")) if info["total"] else None
        except Exception as exc:
            self.log(f"{year}년 건수 확인: 화면의 건수를 읽지 못했습니다({type(exc).__name__}), 읽은 행 {len(rows)}건")
            self.count_check_notes[year] = f"{year}년 건수 확인 못 함(읽은 행 {len(rows)}건)"
            return
        if info["keys"] and "keys" not in self._diag_logged:
            self._diag_logged.add("keys")
            self.log("과세내역 행 데이터 항목(실제 화면 확인용): " + ", ".join(info["keys"]))
        self.log(f"{year}년 건수 확인: 화면 {'총 건수 표시 없음' if total is None else f'총 {total}건'}, "
                 f"읽은 행 {len(rows)}건, 쪽 나눔 요소 {'있음' if info['paging'] else '없음'}"
                 + (", 다음 쪽 있음" if info["more"] else ""))
        if total is not None:
            if total != len(rows):
                self.count_check_notes[year] = f"{year}년 화면 안내 총 {total}건·읽은 행 {len(rows)}건"
        elif info["more"]:
            self.count_check_notes[year] = f"{year}년 다음 쪽이 있음(읽은 행 {len(rows)}건)"

    def query_tax_items(self, name, rrn, years, wait_captcha):
        """조회 화면을 복구해 최대 3회 시도한다. 등록/발급은 반복하지 않는다."""
        def query():
            self.count_check_notes = {}
            self.open_target_search(name, rrn, wait_captcha)
            return self.collect_tax_items(years)
        return self._retry_query(query)

    def reopen_target_search(self, name, rrn, wait_captcha):
        """새 신청을 위해 발급신청 화면부터 조회 팝업까지 다시 연다(최대 3회)."""
        self._retry_query(lambda: self.open_target_search(name, rrn, wait_captcha))

    def _retry_query(self, action):
        from playwright.sync_api import Error as BrowserError

        for attempt in range(1, 4):
            self.check_stop()
            try:
                return action()
            except StopRequested:
                raise
            except (BrowserError, RuntimeError) as exc:
                self.check_stop()
                if attempt == 3 or self.page.is_closed():
                    raise
                self.log(f"과세내역 조회 실패: {exc} / 자동 재시도 {attempt + 1}/3")
                # 이벤트를 처리하면서 대기해야 중지 버튼과 브라우저 종료에 반응한다.
                for _ in range(attempt * 8):
                    self.check_stop()
                    self.page.wait_for_timeout(250)

    def collect_tax_items(self, years):
        """연도별로 각각 검색해 항목 목록을 모은다. 팝업은 열어 둔 채로 둔다.
        같은 납세번호가 두 연도에 나오면(연도 필터가 안 먹었거나 과세연도·부과연도가 겹침)
        처음 나온 연도에만 둔다. 발급은 납세번호로 하므로 빠지는 항목은 없다."""
        items, seen, repeated = [], set(), 0
        for y in years:
            for r in self.search_year(y):
                if r["key"] in seen:
                    repeated += 1
                    continue
                seen.add(r["key"])
                r["year"] = y
                items.append(r)
        if repeated:
            self.log(f"다른 연도에서 이미 조회된 항목 {repeated}건은 한 번만 표시합니다 (같은 납세번호).")
        return items

    def issue_selected(self, selected):
        """선택 항목만 체크 -> 확인 -> 출력옵션 -> 제출"""
        page = self.page
        self.application_ids_before = None
        self.submitted_request_id = None
        if not selected:
            raise RuntimeError("선택한 발급 항목이 없습니다.")
        by_year = {}
        for it in selected:
            keys = by_year.setdefault(it["year"], set())
            if not it["key"] or it["key"] in keys:
                raise RuntimeError("동일한 표시 내용의 항목을 구분할 수 없어 발급을 중단했습니다.")
            keys.add(it["key"])

        for y, keys in sorted(by_year.items()):
            self.check_stop()
            rows = self.search_year(y)
            row_keys = [r["key"] for r in rows]
            if len(row_keys) != len(set(row_keys)):
                raise RuntimeError(f"{y}년 조회 결과에 중복 항목이 있어 발급을 중단했습니다.")
            if not keys.issubset(row_keys):
                raise RuntimeError(f"{y}년 선택 항목이 재조회 결과에서 누락됐습니다. 다시 조회해 주세요.")
            for r in rows:
                self.check_stop()
                want = r["key"] in keys
                if want != r["checked"]:
                    page.evaluate("(i) => document.querySelectorAll('input[name=chkItem]')[i].click()", r["idx"])
            page.wait_for_timeout(300)
            verified = self._read_search_rows()
            if ([r["key"] for r in verified] != row_keys
                    or {r["key"] for r in verified if r["checked"]} != keys):
                raise RuntimeError(f"{y}년 실제 체크 결과가 선택 항목과 달라 발급을 중단했습니다.")
            self.log(f"{y}년 {len(keys)}건 체크")

        if len(by_year) > 1:
            self._verify_selection_retained(by_year)

        self.check_stop()
        # 제출 전에 기존 신청번호를 확보한다. 신청 화면은 그대로 유지한다.
        history_page = self.ctx.new_page()
        try:
            history_page.goto(WETAX_CERT_LIST, wait_until="domcontentloaded")
            self.application_ids_before = {
                r["request_id"] for r in self._wait_application_rows(history_page)
            }
        finally:
            history_page.close()
        self.check_stop()
        page.click("#btnConfirm")
        page.wait_for_timeout(1500)

        page.evaluate("""() => {
            for (const id of ['txtObrgMarkYn', 'txtObrgMarkYn2']) {
                const c = document.getElementById(id);
                if (c && !c.checked) c.click();
            }
        }""")
        self.check_stop()

        self.log("제출")
        self.last_dialog = None
        page.click("#btnTxtCtfdIssu")
        try:
            page.wait_for_url(lambda u: "G010401M91" in u, timeout=30000)
        except Exception:
            msg = self.last_dialog or "신청내역 화면으로 이동하지 않았습니다."
            raise RuntimeError(f"제출 실패: {msg}")
        self.log("발급 신청 완료 (문서발급 신청내역)")

    def _verify_selection_retained(self, by_year):
        """모든 연도를 체크한 뒤 연도마다 다시 검색해, 앞서 한 체크가 남아 있는지 본다.
        하나라도 사라졌으면 한 번에 신청할 때 빠지는 항목이 생기므로 제출하지 않는다."""
        for y, keys in sorted(by_year.items()):
            self.check_stop()
            rows = self.search_year(y)
            if {r["key"] for r in rows if r["checked"]} != keys:
                self.log(f"{y}년 체크가 다른 연도 검색 뒤 유지되지 않았습니다.")
                raise SelectionNotRetained(
                    "위택스가 연도 간 선택을 유지하지 않아 한 번에 신청할 수 없습니다.")
        self.log(f"{len(by_year)}개 연도의 체크가 모두 유지됨 - 한 번에 신청합니다.")

    def _wait_application_rows(self, page):
        # 첫 table은 숨은 안내 표일 수 있다. 실제 내역의 행 데이터가 준비될 때까지 기다린다.
        for attempt in range(30):
            self.check_stop()
            try:
                return self._read_application_rows(page)
            except RuntimeError:
                if attempt == 29:
                    raise
            page.wait_for_timeout(500)

    def _read_application_rows(self, page):
        """실제 위택스 행 데이터의 민원 ID로 신청내역을 식별한다."""
        result = page.evaluate("""() => {
            const clean = s => s.replace(/\\s+/g, '');
            const liveTable = document.querySelector('#tblListIssuDtcnInq');
            if (liveTable && liveTable.getClientRects().length) {
                const rows = [];
                let empty = false, invalid = false;
                for (const row of liveTable.querySelectorAll('tbody tr')) {
                    row.removeAttribute('data-wetax-verified-request-id');
                    if (!row.getClientRects().length) continue;
                    const data = window.jQuery ? window.jQuery(row).data('rowData') : null;
                    if (!data) {
                        if (clean(row.textContent) === '발급내역이존재하지않습니다.') empty = true;
                        else invalid = true;
                        continue;
                    }
                    const request_id = String(data.cvlcptId || '').trim();
                    if (!request_id) { invalid = true; continue; }
                    // 표시 순서가 바뀌어도 검증한 민원 ID의 행만 선택한다.
                    row.setAttribute('data-wetax-verified-request-id', request_id);
                    rows.push({request_id, source: 'wetax',
                        cells: Array.from(row.cells).map(c => c.textContent.trim())});
                }
                return {supported: true, rows, empty, invalid};
            }
            const labels = new Set(['신청번호', '접수번호', '발급신청번호', '민원접수번호']);
            const rows = [];
            let supported = false;
            let empty = false;
            let invalid = false;
            for (const table of document.querySelectorAll('table')) {
                if (!table.getClientRects().length) continue;
                const header = table.querySelector('thead tr') || table.querySelector('tr');
                if (!header) continue;
                const headers = Array.from(header.cells);
                const col = headers.findIndex(c => labels.has(clean(c.textContent)));
                if (col < 0) continue;
                supported = true;
                for (const row of table.querySelectorAll('tbody tr')) {
                    if (!row.getClientRects().length || row === header) continue;
                    const cells = Array.from(row.cells);
                    if (cells.length !== headers.length || cells.some(c => c.colSpan !== 1)) {
                        if (/조회.*없|신청.*없|내역.*없|데이터.*없/.test(clean(row.textContent))) empty = true;
                        else invalid = true;
                        continue;
                    }
                    const request_id = clean(cells[col].textContent);
                    if (!request_id || request_id === '-') { invalid = true; continue; }
                    rows.push({request_id,
                        cells: cells.map(c => c.textContent.trim())});
                }
            }
            return {supported, rows, empty, invalid};
        }""")
        if not result["supported"]:
            raise RuntimeError("신청내역의 신청번호 열을 확인할 수 없습니다. 위택스 화면에서 직접 확인해 주세요.")
        if result["invalid"] or (not result["rows"] and not result["empty"]):
            raise RuntimeError("신청내역 로딩 완료와 신청번호를 확인할 수 없습니다. 화면을 확인한 뒤 다시 진행해 주세요.")
        rows = result["rows"]
        ids = [r["request_id"] for r in rows]
        if len(ids) != len(set(ids)):
            raise RuntimeError("신청번호가 중복되어 출력 대상을 구분할 수 없습니다.")
        return rows

    def _find_submitted_row(self, name):
        if self.application_ids_before is None:
            raise RuntimeError("제출 전 신청내역이 없어 새 신청을 확인할 수 없습니다.")
        self._wait_application_rows(self.page)
        for _ in range(30):
            self.check_stop()
            rows = self._read_application_rows(self.page)
            new_rows = [r for r in rows
                        if r["request_id"] not in self.application_ids_before
                        and name in r["cells"]]
            if len(new_rows) > 1:
                raise RuntimeError("동일 납세자의 새 신청이 여러 건입니다. 신청내역에서 직접 확인해 주세요.")
            if new_rows:
                self.submitted_request_id = new_rows[0]["request_id"]
                return self._row_locator(new_rows[0])
            self.page.wait_for_timeout(500)
        raise RuntimeError("신청은 제출됐지만 새 신청번호를 확인하지 못했습니다. 재신청 전에 신청내역을 확인해 주세요.")

    def _row_locator(self, row_data):
        request_id = row_data["request_id"]
        if row_data.get("source") == "wetax":
            row = self.page.locator(
                '#tblListIssuDtcnInq tbody tr[data-wetax-verified-request-id='
                + json.dumps(request_id) + ']')
        else:
            pattern = re.compile(r"^\s*" + r"\s*".join(
                re.escape(c) for c in request_id) + r"\s*$")
            row = self.page.locator("table tbody tr").filter(
                has=self.page.locator("td", has_text=pattern))
        if row.count() != 1:
            raise RuntimeError("신청번호에 해당하는 출력 행을 하나로 확인할 수 없습니다.")
        return row

    def _request_row(self, request_id, name):
        """이미 확정한 신청번호의 행만 고른다. 납세자 이름이 다르면 출력하지 않는다."""
        rows = self._read_application_rows(self.page)
        row = next((r for r in rows if r["request_id"] == request_id), None)
        if row is None:
            raise RuntimeError(f"신청내역에서 신청번호 {request_id}를 찾지 못했습니다. "
                               "재신청하지 말고 위택스 신청내역에서 직접 확인해 주세요.")
        if name not in row["cells"]:
            raise RuntimeError(f"신청번호 {request_id}의 납세자 이름이 {name}과 달라 출력하지 않았습니다.")
        return self._row_locator(row)

    def confirm_submission(self, name: str) -> str:
        """제출 직후 신청내역에서 새 신청번호를 확정한다. 다음 신청을 내기 전에 불러야 한다 —
        뒤의 신청도 기준선에 없는 새 행이라 나중에는 이번 신청과 구분하지 못한다."""
        if "G010401M91" not in self.page.url:
            self.page.goto(WETAX_CERT_LIST, wait_until="domcontentloaded")
            self.page.wait_for_timeout(800)
        self._find_submitted_row(name)
        self.log(f"신청번호 확인: {self.submitted_request_id}")
        return self.submitted_request_id

    def _wait_request_completed(self, request_id=None):
        """새 신청의 민원상태가 '완료'가 될 때까지 기다린다. 신청 직후(상태 '신청')에는
        [출력]이 눌려도 창이 열리지 않는다. 위택스 안내는 결과 확인을 5분 뒤로 안내한다.
        기다리기만 하고 위택스에 신청·제출은 다시 보내지 않는다(화면 새로고침만)."""
        request_id = request_id or self.submitted_request_id
        started = time.time()
        last_log = started
        while True:
            rows = self._read_application_rows(self.page)
            row = next((r for r in rows if r["request_id"] == request_id), None)
            if row is None:
                raise RuntimeError("신청내역에서 새 신청이 사라졌습니다. 위택스 신청내역을 직접 확인해 주세요.")
            if row.get("source") != "wetax" or "완료" in row["cells"]:
                return
            if any(c in ("반려", "불가", "실패", "취소") for c in row["cells"]):
                raise RuntimeError("신청이 완료되지 않고 거절·실패 상태입니다. 위택스 신청내역을 직접 확인해 주세요.")
            waited = time.time() - started
            if waited > WETAX_RESULT_WAIT_SEC:
                raise RuntimeError(
                    f"신청 후 {WETAX_RESULT_WAIT_SEC // 60}분이 지나도 민원상태가 '완료'가 되지 않았습니다. "
                    "재신청하지 말고 위택스 신청내역에서 직접 확인해 주세요.")
            if time.time() - last_log >= 30:
                self.log(f"민원상태 '완료' 대기 중 ({int(waited)}초 경과)")
                last_log = time.time()
            for _ in range(20):
                self.check_stop()
                self.page.wait_for_timeout(500)
            self._refresh_application_page()

    def _refresh_application_page(self):
        self.page.reload(wait_until="domcontentloaded")
        self._wait_application_rows(self.page)

    def print_certificate(self, name: str, label: str = "") -> Path:
        """제출 전후 신청번호를 대조한 새 신청의 PDF만 저장한다."""
        return self.print_request(self.confirm_submission(name), name, label)

    def print_request(self, request_id: str, name: str, label: str = "") -> Path:
        """confirm_submission으로 확정한 신청번호의 민원상태가 '완료'가 되면 그 행의 PDF만 저장한다.
        그 사이 다른 신청을 내도 된다(신청번호로만 행을 고른다)."""
        try:
            return self._save_print_request(request_id, name, label)
        except StopRequested:
            raise
        except Exception as exc:
            # Playwright 오류에는 접속 주소 또는 PDF 이미지가 포함될 수 있다.
            detail = "공식 인쇄본을 저장하지 못했습니다."
            if type(exc) in (RuntimeError, OfficialPrintError):
                detail = str(exc)
            raise OfficialPrintError(f"{PRINT_CHECK_NEEDED}: 신청번호 {request_id}. {detail} "
                                     "재신청하지 말고 위택스 신청내역에서 확인·출력하세요.") from None

    def _save_print_request(self, request_id: str, name: str, label: str) -> Path:
        page = self.page
        if "G010401M91" not in page.url:
            page.goto(WETAX_CERT_LIST, wait_until="domcontentloaded")
            page.wait_for_timeout(800)
        self._wait_application_rows(page)
        self._wait_request_completed(request_id)
        row = self._request_row(request_id, name)     # 새로고침 뒤 같은 신청 행을 다시 확정한다
        row.wait_for(state="visible", timeout=15000)
        self.log(f"출력: {name} 신청번호 {request_id} (PDF 뷰어 열기)")
        if self._print_init_context is not self.ctx:
            self.ctx.add_init_script(PRINT_INIT_SCRIPT)
            self._print_init_context = self.ctx

        # 팝업 차단 대비: window.open 호출 URL도 기록해 둔다
        page.evaluate("""() => {
            window.__opened = [];
            const oo = window.open;
            window.open = function(u, n, f) { window.__opened.push(String(u)); return oo.apply(window, arguments); };
        }""")
        popup = None
        try:
            try:
                with page.expect_popup(timeout=15000) as pi:
                    row.locator("button", has_text="출력").click()
                popup = pi.value
            except StopRequested:
                raise
            except Exception:
                urls = page.evaluate("() => window.__opened || []")
                if not urls:
                    raise RuntimeError("출력 창이 열리지 않았습니다.")
                popup = self.ctx.new_page()
                popup.goto(urls[-1], wait_until="domcontentloaded")
            popup.on("dialog", self._on_dialog)
            self.log("공식 인쇄본 렌더링 대기")
            data = render_pdf(popup, self.ctx, self.check_stop, PRINT_RENDER_WAIT_SEC,
                              viewer_url_fragment="/viewer.jsp")
        finally:
            if popup is not None:
                try:
                    popup.close()
                except Exception:
                    pass

        self.check_stop()
        OUT_DIR.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        suffix = f"_{label}" if label else ""
        out = OUT_DIR / f"지방세과세증명서_{name}{suffix}_{stamp}.pdf"
        staged = None
        try:
            with tempfile.NamedTemporaryFile(dir=OUT_DIR, suffix=".tmp", delete=False) as file:
                staged = Path(file.name)
                file.write(data)
            staged.replace(out)
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)
        self.log(f"PDF 저장: {out}")
        return out


def preload_native_modules():
    """pywin32의 win32ui(MFC)를 메인 스레드에서 미리 불러 둔다.

    인증서 창 처리 때 pywinauto가 win32ui를 import 하는데, 이것이 브라우저 스레드에서
    처음 일어나면서 OCR 적재 스레드와 겹칠 때 Python 전체가 접근 위반(0xc0000005)으로
    죽은 사례가 있다(충돌 덤프에서 win32ui 초기화 중 python312.dll 오류 확인).
    한 번 불린 모듈은 다시 초기화되지 않으므로 메인 스레드에서 먼저 불러 둔다."""
    try:
        import win32ui  # noqa: F401
    except Exception:
        pass


def enable_crash_log():
    """Python이 통째로 죽을 때 모든 스레드의 위치를 logs/crash.log 에 남긴다.
    함수 이름과 줄 번호만 기록되고 변수 값(개인정보)은 남지 않는다."""
    import faulthandler
    try:
        log_dir = BASE_DIR / "logs"
        log_dir.mkdir(exist_ok=True)
        handle = open(log_dir / "crash.log", "a", encoding="utf-8")
        handle.write(f"\n=== 시작 {datetime.now():%Y-%m-%d %H:%M:%S} ===\n")
        handle.flush()
        faulthandler.enable(handle, all_threads=True)
        return handle
    except Exception:
        return None


# ----------------------------------------------------------------------------
# GUI
# ----------------------------------------------------------------------------
class App(tk.Tk):
    def __init__(self):
        try:  # 고해상도 화면에서 흐릿함/IME 글자 크기 튐 방지
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        super().__init__()
        preload_native_modules()
        self.title(f"위택스 위임자 등록 자동화 {APP_VERSION}")
        # Tk 글꼴은 DPI를 반영한 pixel 단위로 지정한다.
        # Windows IME 조합 글꼴은 별도이므로 이름 칸에 포커스가 올 때 동기화한다.
        font_pixels = max(1, round(self.winfo_fpixels("1i") * 10 / 72))
        self.ui_font = tkfont.Font(
            self, name="WetaxUIFont", family="맑은 고딕", size=-font_pixels
        )
        self.option_add("*Font", self.ui_font.name)
        style = ttk.Style(self)
        for cls in ("TLabel", "TButton", "TCheckbutton", "TEntry", "TSpinbox"):
            style.configure(cls, font=self.ui_font)
        self.geometry("1380x720")
        self.minsize(1100, 620)
        self.resizable(True, True)
        self.cfg = load_config()
        self._vault = open_vault_or_none()
        self._using_vault_ui = self._vault is not None
        self._build()

    def _build(self):
        frm = ttk.Frame(self, padding=14)
        frm.pack(fill="both", expand=True)
        frm.rowconfigure(9, weight=1)

        ttk.Label(frm, text="이름").grid(row=0, column=0, sticky="w", pady=4)
        self.name_var = tk.StringVar()
        self.name_entry = tk.Entry(frm, textvariable=self.name_var, width=40, font=self.ui_font,
                                   relief="solid", bd=1)
        self.name_entry.grid(row=0, column=1, sticky="w", ipady=2)
        self.name_entry.bind("<FocusIn>", self._sync_name_ime, add="+")
        self.name_entry.bind("<KeyRelease>", self._sync_name_ime, add="+")

        ttk.Label(frm, text="주민등록번호").grid(row=1, column=0, sticky="w", pady=4)
        rrn_row = ttk.Frame(frm)
        rrn_row.grid(row=1, column=1, sticky="w")
        self.rrn1_var = tk.StringVar()
        self.rrn2_var = tk.StringVar()
        vcmd1 = (self.register(lambda v: v.isdigit() or v == "") , "%P")
        self.rrn1 = tk.Entry(rrn_row, textvariable=self.rrn1_var, width=8, font=self.ui_font,
                             relief="solid", bd=1, validate="key", validatecommand=vcmd1, justify="center")
        self.rrn1.pack(side="left", ipady=2)
        ttk.Label(rrn_row, text=" - ").pack(side="left")
        self.rrn2 = tk.Entry(rrn_row, textvariable=self.rrn2_var, width=9, font=self.ui_font,
                             relief="solid", bd=1, validate="key", validatecommand=vcmd1, justify="center")
        self.rrn2.pack(side="left", ipady=2)
        self.rrn1_var.trace_add("write", self._on_rrn1_change)
        self.rrn2_var.trace_add("write", self._on_rrn2_change)
        self.rrn2.bind("<BackSpace>", self._on_rrn2_backspace)

        ttk.Label(frm, text="과세연도").grid(row=2, column=0, sticky="w", pady=4)
        yr_row = ttk.Frame(frm)
        yr_row.grid(row=2, column=1, sticky="w")
        this_year = datetime.now().year
        self.year1_var = tk.StringVar(value=str(self.cfg.get("year1", this_year)))
        self.year2_var = tk.StringVar(value=str(self.cfg.get("year2", this_year)))
        vcmd_y = (self.register(lambda v: (v.isdigit() and len(v) <= 4) or v == ""), "%P")
        tk.Entry(yr_row, textvariable=self.year1_var, width=6, font=self.ui_font, relief="solid", bd=1,
                 justify="center", validate="key", validatecommand=vcmd_y).pack(side="left", ipady=2)
        ttk.Label(yr_row, text=" ~ ").pack(side="left")
        tk.Entry(yr_row, textvariable=self.year2_var, width=6, font=self.ui_font, relief="solid", bd=1,
                 justify="center", validate="key", validatecommand=vcmd_y).pack(side="left", ipady=2)
        ttk.Label(yr_row, text="  (연도별로 각각 조회 후 항목을 선택해 발급)").pack(side="left")

        self.pw_var = tk.StringVar()
        self.save_pw_var = tk.BooleanVar(value=bool(self.cfg.get("cert_password")))
        self.cert_idx_var = tk.StringVar(value=str(self.cfg.get("cert_index", 1)))
        self.cert_status_var = tk.StringVar()
        self.cert_status_label = None
        self.cert_vault_btn = None

        if self._using_vault_ui:
            # 공통 로그인 금고 연결 모드: 화면에 비밀번호 입력칸을 두지 않고 상태 카드 + 별도 금고 팝업으로 연결한다.
            card = ttk.LabelFrame(frm, text="공동인증서 (공통 로그인 금고)", padding=(10, 8))
            card.grid(row=3, column=0, columnspan=2, rowspan=3, sticky="ew", pady=(6, 4))
            self.cert_status_label = tk.Label(
                card,
                textvariable=self.cert_status_var,
                anchor="w",
                justify="left",
                font=self.ui_font,
                wraplength=460,
            )
            self.cert_status_label.pack(fill="x", anchor="w", pady=(0, 6))
            card_btns = ttk.Frame(card)
            card_btns.pack(fill="x", anchor="w")
            self.cert_vault_btn = ttk.Button(
                card_btns,
                text="공동인증서 금고 설정",
                command=self.on_open_cert_vault,
            )
            self.cert_vault_btn.pack(side="left")
            ttk.Button(
                card_btns,
                text="상태 새로고침",
                command=self._refresh_cert_status,
            ).pack(side="left", padx=(6, 0))
            ttk.Label(
                card,
                text="비밀번호는 금고 창에서만 입력·암호화되며, 이 화면과 로그·AI에는 노출되지 않습니다.",
            ).pack(anchor="w", pady=(6, 0))
            self._cleanup_legacy_plain_config()
            self._refresh_cert_status()
        else:
            # 공통 로그인 금고 미설치·비활성화 환경 폴백: 기존 입력칸 유지
            ttk.Label(frm, text="공동인증서 비밀번호").grid(row=3, column=0, sticky="w", pady=4)
            ttk.Entry(frm, textvariable=self.pw_var, width=40, show="*").grid(row=3, column=1, sticky="w")

            ttk.Checkbutton(frm, text="인증서 비밀번호 저장 (암호화하여 config.json 에 저장)",
                            variable=self.save_pw_var).grid(row=4, column=1, sticky="w", pady=2)

            ttk.Label(frm, text="인증서 순번").grid(row=5, column=0, sticky="w", pady=4)
            idx_row = ttk.Frame(frm)
            idx_row.grid(row=5, column=1, sticky="w")
            ttk.Spinbox(idx_row, from_=1, to=20, width=5, textvariable=self.cert_idx_var).pack(side="left")
            ttk.Label(idx_row, text="  (인증서 창 목록에서 위에서 몇 번째인지, 기본 1)").pack(side="left")

            if self.cfg.get("cert_password"):
                try:
                    self.pw_var.set(_unprotect(self.cfg["cert_password"]))
                except Exception:
                    pass
                self._migrate_legacy_password()

        step_row = ttk.Frame(frm)
        step_row.grid(row=6, column=1, sticky="w", pady=2)
        self.do_delegate_var = tk.BooleanVar(value=True)
        self.do_issue_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(step_row, text="위임자 등록", variable=self.do_delegate_var).pack(side="left")
        ttk.Checkbutton(
            step_row,
            text="과세내역 조회 후 선택 발급",
            variable=self.do_issue_var,
        ).pack(side="left", padx=8)

        btn_row = ttk.Frame(frm)
        btn_row.grid(row=7, column=1, sticky="e", pady=10)
        self.run_btn = ttk.Button(btn_row, text="실행", command=self.on_run)
        self.run_btn.pack(side="left", padx=4)
        self.stop_btn = ttk.Button(btn_row, text="중지", command=self.on_stop, state="disabled")
        self.stop_btn.pack(side="left")
        self.batch_btn = ttk.Button(btn_row, text="명단 엑셀로 일괄 실행", command=self.on_run_batch)
        self.batch_btn.pack(side="left", padx=4)
        self.template_btn = ttk.Button(btn_row, text="명단 양식 받기", command=self.on_save_template)
        self.template_btn.pack(side="left")
        self.output_btn = ttk.Button(btn_row, text="저장 폴더 열기", command=self.on_open_output)
        self.output_btn.pack(side="left", padx=4)
        self.stop_event = threading.Event()
        # Playwright sync API는 만든 스레드에서만 쓸 수 있으므로, 브라우저를 소유한
        # 스레드 하나가 실행 요청을 차례로 처리한다. 중지해도 브라우저는 남는다.
        self.bot = None
        self._jobs = queue.Queue()
        self._browser_thread = None
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        ttk.Label(frm, text="진행 로그").grid(row=8, column=0, sticky="nw")
        self.log_box = tk.Text(frm, height=7, width=58, state="disabled")
        self.log_box.grid(row=8, column=1, sticky="nsew")

        ttk.Separator(frm, orient="vertical").grid(
            row=0, column=2, rowspan=10, sticky="ns", padx=(14, 8)
        )
        self.selection_host = ttk.Frame(frm)
        self.selection_host.grid(row=0, column=3, rowspan=10, sticky="nsew")
        frm.columnconfigure(3, weight=1)
        self._show_selection_status(
            "과세내역을 조회하면 이곳에 연도별 발급 항목이 표시됩니다."
        )

    def _cleanup_legacy_plain_config(self):
        """금고 연결 모드에서도 예전 평문/b64 형식의 config.json 비밀번호는 화면에 채우지 않고 DPAPI로 정리한다."""
        token = self.cfg.get("cert_password", "")
        if not token or token.startswith("dpapi:"):
            return
        try:
            raw = _unprotect(token)
            if not raw:
                raise ValueError("empty")
            self.cfg["cert_password"] = _protect(raw)
        except Exception:
            self.cfg.pop("cert_password", None)
        save_config(self.cfg)

    def _migrate_legacy_password(self):
        """예전 버전이 평문에 가깝게(b64:/접두사 없음) 저장한 비밀번호를 없앤다.
        DPAPI로 다시 암호화할 수 있으면 바꿔 쓰고, 안 되면 저장값을 지운다."""
        token = self.cfg.get("cert_password", "")
        if not token or token.startswith("dpapi:"):
            return
        pw = self.pw_var.get()
        try:
            if not pw:
                raise ValueError("empty")
            self.cfg["cert_password"] = _protect(pw)
        except Exception:
            self.cfg.pop("cert_password", None)
            self.save_pw_var.set(False)
        save_config(self.cfg)

    def _refresh_cert_status(self):
        """복호화 없이 공통 로그인 금고의 공동인증서(cert) 등록·잠금 상태를 표시한다."""
        status = get_cert_status("cert", config_loader=lambda: self.cfg, vault=getattr(self, "_vault", None))
        if status["corrupted"]:
            text = "⚠ 금고 파일 손상 — [공동인증서 금고 설정]에서 다시 저장해 주세요."
            color = "#b91c1c"
        elif status["auth_blocked"]:
            text = (
                "⚠ 비밀번호 거절로 잠금 방지 중(AUTH_BLOCKED) — [공동인증서 금고 설정]에서 "
                "비밀번호를 바꿔 저장하거나, 맞다면 「그대로 한 번 더 시도 (잠금 해제)」를 누르세요."
            )
            color = "#b91c1c"
        elif status["registered"]:
            hint = f"  {status['display_hint']}" if status["display_hint"] else ""
            saved = f" · 변경 {status['saved_at'][:10]}" if status["saved_at"] else ""
            text = f"● 금고 등록됨{hint}{saved}"
            color = "#15803d"
        elif status["legacy_config_present"]:
            text = (
                f"◐ 기존 config.json 사용 중 (순번 {status['legacy_cert_index']}) — "
                "[공동인증서 금고 설정]으로 등록하면 전자신고와 함께 관리됩니다."
            )
            color = "#b45309"
        else:
            text = "○ 미등록 — [공동인증서 금고 설정] 버튼을 눌러 공동인증서를 등록하세요."
            color = "#475569"
        self.cert_status_var.set(text)
        if getattr(self, "cert_status_label", None) is not None:
            self.cert_status_label.configure(foreground=color)
        return status

    def on_open_cert_vault(self):
        """별도 프로세스로 공통 로그인 금고의 공동인증서(cert) 카드 팝업을 비동기 실행한다."""
        if getattr(self, "_cert_card_opening", False) is True:
            return
        self._cert_card_opening = True
        btn = getattr(self, "cert_vault_btn", None)
        if btn is not None:
            btn.configure(state="disabled")
        vault = getattr(self, "_vault", None)

        def _finish(changed, error):
            self._cert_card_opening = False
            if btn is not None:
                try:
                    btn.configure(state="normal")
                except Exception:
                    pass
            if error is not None:
                messagebox.showerror("공동인증서 금고 설정", mask_text(str(error)))
                return
            self._refresh_cert_status()
            if changed:
                self.log("공동인증서 금고 설정이 갱신되었습니다.")

        def _worker():
            try:
                changed = launch_cert_card("cert", vault=vault)
                error = None
            except Exception as exc:
                changed = False
                error = exc
            self.after(0, lambda c=changed, e=error: _finish(c, e))

        threading.Thread(target=_worker, daemon=True).start()

    def _resolve_gui_credentials(self):
        """금고 모드에서 실행 직전 공동인증서 자격 증명을 이중 읽기로 꺼낸다."""
        try:
            return resolve_cert_credentials(
                "cert",
                config_loader=lambda: self.cfg,
                unprotect_fn=_unprotect,
                vault=getattr(self, "_vault", None),
            )
        except CertAuthBlockedError as exc:
            self._refresh_cert_status()
            messagebox.showwarning("인증서 잠금 방지", str(exc))
            return None
        except CertNotRegisteredError:
            self._refresh_cert_status()
            messagebox.showwarning(
                "공동인증서 미등록",
                "로그인 금고에 공동인증서가 등록되어 있지 않습니다.\n"
                "[공동인증서 금고 설정] 버튼을 눌러 먼저 등록해 주세요.",
            )
            return None
        except CertCredentialError as exc:
            self._refresh_cert_status()
            messagebox.showerror("로그인 금고 오류", str(exc))
            return None

    def _sync_name_ime(self, event=None):
        sync_composition_font(self.name_entry, self.ui_font)

    def on_save_template(self):
        """빈 일괄 처리 명단 양식을 사용자가 고른 곳에 저장하고 연다."""
        path = filedialog.asksaveasfilename(
            parent=self, title="명단 양식 저장", defaultextension=".xlsx",
            initialfile="일괄처리_명단양식.xlsx", filetypes=[("Excel 명단", "*.xlsx")])
        if not path:
            return
        try:
            make_template(path)
        except BatchListError as e:
            messagebox.showerror("명단 양식", str(e))
            return
        except OSError as e:
            # 같은 이름의 파일이 Excel에 열려 있으면 덮어쓸 수 없다.
            messagebox.showerror("명단 양식", f"양식을 저장할 수 없습니다.\n{path}\n\n{e}")
            return
        self.log(f"명단 양식 저장: {path}")
        try:
            os.startfile(path)
        except OSError:
            messagebox.showinfo("명단 양식", f"명단 양식을 저장했습니다.\n{path}")

    def on_open_output(self):
        try:
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            os.startfile(str(OUT_DIR))
        except OSError as exc:
            messagebox.showerror("저장 폴더", f"저장 폴더를 열 수 없습니다.\n{OUT_DIR}\n\n{exc}")

    def _show_selection_status(self, text):
        """메인 화면 오른쪽의 발급 항목 영역을 안내 문구로 바꾼다."""
        for child in self.selection_host.winfo_children():
            child.destroy()
        box = ttk.LabelFrame(self.selection_host, text="발급 항목 선택", padding=12)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text=text, wraplength=650).pack(anchor="nw")

    def _on_rrn1_change(self, *_):
        v = self.rrn1_var.get()
        if len(v) > 6:
            self.rrn1_var.set(v[:6])
            self.rrn2_var.set((v[6:] + self.rrn2_var.get())[:7])
            self.rrn2.focus_set()
            self.rrn2.icursor("end")
        elif len(v) == 6:
            self.rrn2.focus_set()
            self.rrn2.icursor("end")

    def _on_rrn2_change(self, *_):
        v = self.rrn2_var.get()
        if len(v) > 7:
            self.rrn2_var.set(v[:7])

    def _on_rrn2_backspace(self, event):
        if not self.rrn2_var.get():
            self.rrn1.focus_set()
            self.rrn1.icursor("end")
            return "break"

    def log(self, msg: str):
        safe_msg = mask_text(str(msg))
        notice = RUN_LOG.write(safe_msg)
        ts = datetime.now().strftime("%H:%M:%S")
        def _append():
            self.log_box.configure(state="normal")
            self.log_box.insert("end", f"[{ts}] {safe_msg}\n")
            if notice:
                self.log_box.insert("end", f"[{ts}] {notice}\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
        self.after(0, _append)

    def on_run(self):
        name = self.name_var.get().strip()
        rrn = self.rrn1_var.get().strip() + self.rrn2_var.get().strip()
        use_vault = getattr(self, "_using_vault_ui", False) is True
        if use_vault:
            if not name or not rrn:
                messagebox.showwarning("입력 확인", "이름과 주민등록번호를 모두 입력하세요.")
                return
        else:
            pw = self.pw_var.get()
            if not name or not rrn or not pw:
                messagebox.showwarning("입력 확인", "이름, 주민등록번호, 인증서 비밀번호를 모두 입력하세요.")
                return
        try:
            rrn = normalize_rrn(rrn)
        except ValueError as e:
            messagebox.showwarning("입력 확인", str(e))
            return

        try:
            year_texts = [self.year1_var.get().strip(), self.year2_var.get().strip()]
            if not all(re.fullmatch(r"\d{4}", text) for text in year_texts):
                raise ValueError("연도 형식")
            y1, y2 = map(int, year_texts)
            if not all(len(str(year)) == 4 for year in (y1, y2)):
                messagebox.showwarning("입력 확인", "과세연도는 0으로 시작하지 않는 4자리 숫자로 입력하세요.")
                return
        except ValueError:
            messagebox.showwarning("입력 확인", "과세연도를 4자리 숫자로 입력하세요.")
            return
        if y1 > y2:
            y1, y2 = y2, y1
        if y2 - y1 > 10:
            messagebox.showwarning("입력 확인", "연도 범위는 최대 10년까지 지정하세요.")
            return
        self.years = list(range(y1, y2 + 1))
        self.cfg["year1"], self.cfg["year2"] = y1, y2

        if use_vault:
            creds = self._resolve_gui_credentials()
            if creds is None:
                return
            save_config(self.cfg)
            pw = creds.password
            cert_index = creds.cert_index
        else:
            cert_index = self._cert_index()
            self._store_settings(pw, cert_index)
        # 단계 체크 값은 메인 스레드에서 읽어 넘긴다(브라우저 스레드는 Tk 변수를 만지지 않는다).
        self._start_job(self._worker, (name, rrn, pw, cert_index,
                                       self.do_delegate_var.get(), self.do_issue_var.get()))

    def _cert_index(self):
        try:
            return max(1, int(self.cert_idx_var.get()))
        except ValueError:
            return 1

    def _start_job(self, fn, args):
        self.log(f"프로그램 버전 {APP_VERSION}")      # 문제 보고 때 어느 버전인지 알 수 있게 매 실행 첫 줄에 남긴다
        self.stop_event.clear()
        self.run_btn.configure(state="disabled")
        self.batch_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self._jobs.put((fn, args))
        if not (self._browser_thread and self._browser_thread.is_alive()):
            self._browser_thread = threading.Thread(target=self._browser_loop, daemon=True)
            self._browser_thread.start()

    def on_run_batch(self):
        use_vault = getattr(self, "_using_vault_ui", False) is True
        if not use_vault:
            pw = self.pw_var.get()
            if not pw:
                messagebox.showwarning("입력 확인", "공동인증서 비밀번호를 입력하세요.")
                return
        path = filedialog.askopenfilename(
            parent=self, title="일괄 처리 명단 선택",
            filetypes=[("Excel 명단", "*.xlsx"), ("모든 파일", "*.*")])
        if not path:
            return
        try:
            people = read_batch_list(path)
        except BatchListError as e:
            shown = e.errors[:15] + ([f"... 외 {len(e.errors) - 15}건"] if len(e.errors) > 15 else [])
            messagebox.showwarning("명단 확인", "명단에 고칠 곳이 있어 시작하지 않았습니다.\n\n" + "\n".join(shown))
            return
        steps = []
        if self.do_delegate_var.get():
            steps.append("위임자 등록")
        if self.do_issue_var.get():
            steps.append("과세내역 전체 발급")
        if not steps:
            messagebox.showwarning("입력 확인", "위임자 등록 또는 발급 중 하나 이상을 선택하세요.")
            return
        if not messagebox.askyesno(
                "일괄 실행",
                f"{len(people)}명에 대해 {' / '.join(steps)}을(를) 진행합니다.\n"
                "발급은 명단의 연도에 조회되는 과세내역 전부를 신청합니다.\n\n"
                "모두 성공하면 명단 파일은 자동으로 삭제됩니다. 진행할까요?", parent=self):
            return
        if use_vault:
            creds = self._resolve_gui_credentials()
            if creds is None:
                return
            pw = creds.password
            cert_index = creds.cert_index
        else:
            cert_index = self._cert_index()
            self._store_settings(pw, cert_index)
        self._start_job(self._batch_worker, (people, Path(path), pw, cert_index,
                                             self.do_delegate_var.get(), self.do_issue_var.get()))

    def _store_settings(self, pw, cert_index):
        self.cfg["cert_index"] = cert_index
        # 비밀번호만 저장 (이름/주민번호는 저장하지 않음)
        if self.save_pw_var.get():
            try:
                self.cfg["cert_password"] = _protect(pw)
            except Exception as exc:
                # 암호화할 수 없으면 저장하지 않는다. 평문·인코딩 저장은 금지.
                self.cfg.pop("cert_password", None)
                self.save_pw_var.set(False)
                self.log(f"인증서 비밀번호를 암호화할 수 없어 저장하지 않았습니다: {exc}")
                messagebox.showwarning(
                    "비밀번호 저장 안 함",
                    "인증서 비밀번호를 암호화할 수 없어 저장하지 않았습니다.\n"
                    "(pywin32 설치 확인: py -3.12 -m pip install pywin32)\n\n"
                    "이번 실행은 입력한 비밀번호로 계속 진행합니다.")
        else:
            self.cfg.pop("cert_password", None)
        save_config(self.cfg)

    def _choose_items(self, items):
        """워커 스레드에서 호출: 메인 화면에 항목을 표시하고 선택을 기다린다."""
        done = threading.Event()
        result = []

        def build():
            for child in self.selection_host.winfo_children():
                child.destroy()
            panel = ttk.LabelFrame(
                self.selection_host, text="발급 항목 선택", padding=8
            )
            panel.pack(fill="both", expand=True)
            ttk.Label(
                panel,
                text="발급할 항목을 체크한 뒤 [선택 항목 발급]을 누르세요.",
            ).pack(anchor="w", pady=(0, 6))

            outer = ttk.Frame(panel)
            outer.pack(fill="both", expand=True)
            canvas = tk.Canvas(outer, highlightthickness=0, background="white")
            sb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
            inner = tk.Frame(canvas, background="white")
            inner.bind(
                "<Configure>",
                lambda e: canvas.configure(scrollregion=canvas.bbox("all")),
            )
            inner_window = canvas.create_window((0, 0), window=inner, anchor="nw")
            canvas.bind(
                "<Configure>",
                lambda e: canvas.itemconfigure(inner_window, width=e.width),
            )
            canvas.configure(yscrollcommand=sb.set)
            canvas.pack(side="left", fill="both", expand=True)
            sb.pack(side="right", fill="y")
            canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(-int(e.delta / 120), "units"))

            vars_ = []
            years = sorted({it["year"] for it in items})
            column_specs = (
                ("선택", 5, 0),
                ("세목", 15, 0),
                ("과세대상", 36, 1),
                ("관할", 22, 0),
                ("부과년월", 10, 0),
            )

            def table_cell(parent, text, row, column, *, heading=False, anchor="w"):
                """테두리가 이어진 흰색 표 셀을 만든다."""
                cell_width = column_specs[column][1] * 7
                label = tk.Label(
                    parent,
                    text=text,
                    background="white",
                    foreground="#222222",
                    font=self.ui_font,
                    anchor=anchor,
                    justify="left",
                    width=column_specs[column][1],
                    padx=7,
                    pady=5,
                    wraplength=max(1, cell_width - 14),
                    borderwidth=1,
                    relief="solid",
                )
                label.grid(row=row, column=column, sticky="nsew")
                return label

            for y in years:
                yf = tk.Frame(inner, background="white")
                yf.pack(fill="x", pady=(4, 8), padx=2)
                year_items = [it for it in items if it["year"] == y]
                yvars = []
                head = tk.Frame(yf, background="white")
                head.pack(fill="x", pady=(0, 3))
                tk.Label(
                    head,
                    text=f"{y}년",
                    background="white",
                    font=self.ui_font,
                    anchor="w",
                ).pack(side="left")
                all_var = tk.BooleanVar(value=False)

                def toggle_all(v=all_var, lst=yvars):
                    for bv in lst:
                        bv.set(v.get())

                tk.Checkbutton(
                    head,
                    text="전체 선택",
                    variable=all_var,
                    command=toggle_all,
                    background="white",
                    activebackground="white",
                    selectcolor="white",
                    highlightthickness=0,
                    font=self.ui_font,
                ).pack(side="right", padx=4)

                table = tk.Frame(yf, background="white")
                table.pack(fill="x")
                for col, (title, width, weight) in enumerate(column_specs):
                    table.grid_columnconfigure(col, minsize=width * 7, weight=weight)
                    table_cell(
                        table,
                        title,
                        0,
                        col,
                        heading=True,
                        anchor="center",
                    )

                for it in year_items:
                    # 조회 결과는 확인용으로 먼저 보여 주고, 사용자가 직접 고른
                    # 항목만 발급하도록 모든 항목을 미선택 상태로 시작한다.
                    bv = tk.BooleanVar(value=False)
                    row = len(yvars) + 1
                    check_cell = tk.Frame(
                        table, background="white", borderwidth=1, relief="solid"
                    )
                    check_cell.grid(row=row, column=0, sticky="nsew")
                    tk.Checkbutton(
                        check_cell,
                        variable=bv,
                        background="white",
                        activebackground="white",
                        selectcolor="white",
                        highlightthickness=0,
                    ).pack(expand=True)
                    table_cell(table, it["세목명"], row, 1)
                    table_cell(table, it["과세대상"], row, 2)
                    table_cell(table, it["관할"], row, 3)
                    table_cell(table, it["부과년월"], row, 4, anchor="center")
                    yvars.append(bv)
                    vars_.append((bv, it))

            btns = ttk.Frame(panel)
            btns.pack(fill="x", pady=(8, 0))

            def ok():
                chosen = [it for bv, it in vars_ if bv.get()]
                if not chosen:
                    messagebox.showwarning(
                        "발급 항목 선택",
                        "발급할 항목을 하나 이상 체크해 주세요.",
                        parent=self,
                    )
                    return
                result.extend(chosen)
                canvas.unbind_all("<MouseWheel>")
                self._show_selection_status(
                    f"선택한 {len(chosen)}개 항목의 발급을 처리하고 있습니다."
                )
                done.set()

            def cancel():
                canvas.unbind_all("<MouseWheel>")
                self._show_selection_status("발급 항목 선택이 취소되었습니다.")
                done.set()
            ttk.Button(btns, text="선택 항목 발급", command=ok).pack(side="right", padx=4)
            ttk.Button(btns, text="취소", command=cancel).pack(side="right")

        self.after(0, build)
        self.log("항목 선택 대기 중...")
        while not done.is_set():
            if self.stop_event.is_set():
                return []
            done.wait(0.2)
        self.log(f"{len(result)}건 선택됨")
        return result

    def _ask_captcha(self):
        self.after(0, lambda: messagebox.showinfo(
            "자동입력 방지문자",
            "브라우저에 자동입력 방지문자 창이 떠 있습니다.\n"
            "문자를 입력하고 확인을 누르면 자동으로 이어서 진행됩니다."))

    def on_stop(self):
        self.stop_event.set()
        self.log("중지 요청됨. 현재 단계가 끝나는 대로 멈춥니다.")
        self.stop_btn.configure(state="disabled")

    def _on_close(self):
        """창을 닫으면 진행 중인 작업을 멈추고 브라우저를 닫은 뒤 종료한다."""
        self.stop_event.set()
        self._jobs.put(None)
        deadline = time.monotonic() + 5

        def wait():
            t = self._browser_thread
            if t and t.is_alive() and time.monotonic() < deadline:
                self.after(100, wait)
            else:
                self.destroy()

        wait()

    def _browser_loop(self):
        """브라우저 스레드: 실행 요청을 받아 처리하고, 앱을 닫을 때 브라우저를 닫는다."""
        try:
            while True:
                job = self._jobs.get()
                if job is None:
                    break
                fn, args = job
                fn(*args)
        finally:
            self._close_bot()

    def _close_bot(self):
        if self.bot:
            try:
                self.bot.close()
            except Exception:
                pass
            self.bot = None

    def _ensure_bot(self, pw, cert_index):
        """이전 실행의 브라우저가 살아 있으면 그대로 쓰고, 아니면 새로 연다."""
        secret_pw = wrap_secret(pw)
        active_vault = getattr(self, "_vault", None) if getattr(self, "_using_vault_ui", False) is True else None
        if self.bot and self.bot.is_alive():
            self.log("열려 있는 브라우저를 이어서 사용합니다.")
            self.bot.cert_password = secret_pw
            self.bot.cert_index = max(1, int(cert_index))
            if active_vault is not None:
                self.bot._vault = active_vault
            return self.bot
        self._close_bot()
        self.bot = WetaxBot(
            self.log,
            secret_pw,
            cert_index,
            self.stop_event,
            vault=active_vault,
        )
        self.bot.start()
        return self.bot

    def _worker(self, name, rrn, pw, cert_index, do_delegate, do_issue):
        pdfs = []
        registration_unconfirmed = False
        count_note = ""
        stage = "로그인"
        self._begin_run_log(name, rrn)
        try:
            if do_issue:
                # OCR 모델 초기화가 느리므로 로그인/위임 단계 동안 백그라운드에서 미리 준비한다
                threading.Thread(target=warm_up_solver, daemon=True).start()
            bot = self._ensure_bot(pw, cert_index)

            bot.login()
            if not do_delegate:
                self.log("3단계(위임자 등록) 건너뜀")
            elif self._already_registered(bot, name, rrn):
                self.log("이미 위임 등록된 고객입니다. 등록을 건너뜁니다.")
            else:
                stage = "위임자 등록"
                self._register_with_temporary_excel(bot, name, rrn)
                registration_unconfirmed = True
            if do_issue:
                stage = "과세내역 조회·위임자 선택"
                items = bot.query_tax_items(name, rrn, self.years, self._ask_captcha)
                RUN_LOG.hide_targets(items)
                count_note = count_check_note(bot)
                if not items:
                    raise RuntimeError("조회된 과세내역이 없습니다.")
                selected = self._choose_items(items)
                if not selected:
                    raise StopRequested()
                stage = "발급·출력"
                try:
                    self._issue(bot, name, rrn, selected, pdfs)
                finally:
                    count_note = count_check_note(bot)      # 신청 직전 재조회에서 드러난 것도 넣는다
            registration_only_unconfirmed = registration_unconfirmed and not do_issue
            title = "등록 결과 미확인" if registration_only_unconfirmed else "완료"
            msg = ("위임자 등록 요청됨 · 결과 미확인. 브라우저 화면에서 등록 결과를 확인하세요."
                   if registration_only_unconfirmed else "절차가 끝났습니다.")
            if count_note:
                title = COUNT_CHECK_NEEDED
                msg = f"고른 항목은 신청·저장했지만 {COUNT_CHECK_NEEDED}: {count_note}. {COUNT_CHECK_GUIDE}"
            self.log(f"{msg} 브라우저는 열어 둡니다. 다시 실행하면 이어서 사용합니다.")
            if pdfs:
                msg += "\n\nPDF 저장 위치:\n" + "\n".join(str(p) for p in pdfs)
                for pdf in pdfs:
                    try:
                        os.startfile(pdf)
                    except Exception:
                        pass
            box = messagebox.showwarning if count_note else messagebox.showinfo
            self.after(0, lambda: box(title, msg))
        except StopRequested:
            self.log("중지되었습니다. 브라우저는 열어 둡니다.")
        except Exception as e:
            if isinstance(e, CertAuthBlockedError) and getattr(self, "_using_vault_ui", False) is True:
                self.after(0, self._refresh_cert_status)
            error_message = mask_text(str(e))
            error_message = f"{stage} 단계 실패: {error_message}"
            if registration_unconfirmed:
                error_message += "\n앞선 위임자 등록은 요청됨 · 결과 미확인입니다. 등록 결과를 브라우저에서 확인하세요."
            if count_note:
                error_message += f"\n{COUNT_CHECK_NEEDED}: {count_note}."
            if pdfs:
                # 연도별 신청 도중 멈췄으면 이미 발급된 연도를 알려 중복 재신청을 막는다.
                error_message += "\n\n이미 발급·저장된 PDF:\n" + "\n".join(str(p) for p in pdfs)
            self.log(f"오류: {error_message}")
            self.after(
                0,
                lambda msg=error_message: messagebox.showerror("오류", msg),
            )
        finally:
            self._reset_buttons()

    def _begin_run_log(self, name, rrn):
        RUN_LOG.begin([Person(None, name, rrn)])

    def _reset_buttons(self):
        self.after(0, lambda: (self.run_btn.configure(state="normal"),
                               self.batch_btn.configure(state="normal"),
                               self.stop_btn.configure(state="disabled")))

    def _batch_worker(self, people, source, pw, cert_index, do_delegate, do_issue):
        """명단의 사람마다 등록/발급한다. 한 사람이 실패해도 다음 사람으로 넘어간다.
        발급은 신청만 먼저 내고, 출력은 민원상태 '완료'를 기다려 낸 순서대로 한다. 출력을 기다리는
        동안 다음 사람의 신청을 낸다."""
        results = {}          # 명단 순번 -> (상태, 설명)
        issue = {}            # 명단 순번 -> {"pdfs": [...], "error": 설명 또는 None}
        pending = []          # 낸 순서대로 (명단 순번, 신청번호, 이름표) — 아직 출력하지 않은 신청
        stopped = False
        fatal = None
        confirmed_registrations = set()
        RUN_LOG.begin(people)
        try:
            if do_issue:
                threading.Thread(target=warm_up_solver, daemon=True).start()
            bot = self._ensure_bot(pw, cert_index)
            bot.login()
            if do_delegate:
                confirmed_registrations = self._register_batch(bot, people, results)
            for i, person in enumerate(people):
                if i in results:
                    continue                      # 등록 실패한 사람은 발급하지 않는다
                if not do_issue:
                    results[i] = (("완료", "기존 위임자 목록에서 등록 확인") if i in confirmed_registrations
                                  else ("등록 결과 미확인", "위임자 등록 요청됨 · 위택스 위임자 목록에서 결과를 확인하세요. 확인 전 재등록하지 마세요"))
                    continue
                self.log(f"[{i + 1}/{len(people)}] {person.name} 발급 시작")
                # 세션이 끊겼으면 여기서 다시 로그인한다(안 하면 뒤 사람 전원이 실패한다).
                # 다시 로그인하지 못하는 것은 이 사람만의 문제가 아니므로 아래 사람별 "실패"로 적지 않고
                # 일괄 처리 전체를 멈춘다(이 사람부터 "미처리"로 남고 명단 파일은 보존된다).
                bot.ensure_logged_in()
                submitted = []
                try:
                    items = bot.query_tax_items(person.name, person.rrn, person.years, self._ask_captcha)
                    RUN_LOG.hide_targets(items)
                    if not items:
                        count_note = count_check_note(bot)
                        results[i] = ((COUNT_CHECK_NEEDED, f"{count_note} · 신청한 항목 없음. "
                                       "위택스에서 과세내역이 있는지 확인하세요.") if count_note
                                      else ("발급 없음", "조회된 과세내역 없음"))
                        continue
                    issue[i] = {"pdfs": [], "error": None}
                    # 일괄 모드에서는 명단에 적은 연도의 과세내역 전부가 지정된 발급 대상이다.
                    self._submit(bot, person.name, person.rrn, items, submitted)
                except StopRequested:
                    raise
                except Exception as e:
                    if i in issue:
                        issue[i]["error"] = str(e)     # 결과는 이미 낸 신청을 출력한 뒤 정한다
                    else:
                        results[i] = ("실패", f"과세내역 조회·위임자 선택: {e}")
                    self.log(f"{person.name}: 실패 - {e}")
                finally:
                    # 이미 낸 신청은 실패·중지여도 출력 대상에 남긴다(재신청하면 중복 발급).
                    pending.extend((i, rid, label) for rid, label in submitted)
                    if i in issue:
                        # 신청 직전 재조회에서 드러난 것도 넣으려고 신청 뒤에 읽는다.
                        issue[i]["count_note"] = count_check_note(bot)
                while len(pending) >= PENDING_PRINT_LIMIT:
                    self._print_next(bot, people, pending, issue)
            while pending:
                self._print_next(bot, people, pending, issue)
        except StopRequested:
            stopped = True
        except CertAuthBlockedError as e:
            if getattr(self, "_using_vault_ui", False) is True:
                self.after(0, self._refresh_cert_status)
            self.log(mask_text(str(e)))
            fatal = e.protocol_line
        except Exception as e:
            fatal = mask_text(str(e))
        finally:
            self._settle_issue_results(people, results, issue, pending)
            self._finish_batch(people, source, results, stopped, fatal)
            self._reset_buttons()

    def _print_next(self, bot, people, pending, issue):
        """가장 먼저 낸 신청 하나를 출력한다. 실패한 신청번호를 기록하고 다음으로 넘어간다."""
        i, request_id, label = pending[0]
        name = people[i].name
        bot.ensure_logged_in()
        try:
            issue[i]["pdfs"].append(bot.print_request(request_id, name, label))
        except StopRequested:
            raise
        except Exception as e:
            detail = str(e).removeprefix(f"{PRINT_CHECK_NEEDED}: ") if isinstance(e, OfficialPrintError) else (
                f"신청번호 {request_id}: {e}. 재신청하지 말고 위택스 신청내역에서 확인·출력하세요.")
            issue[i].setdefault("output_errors", []).append(detail)
            self.log(f"{name}: {PRINT_CHECK_NEEDED} - {detail}")
        pending.pop(0)

    def _settle_issue_results(self, people, results, issue, pending):
        unprinted = {}
        for i, request_id, _ in pending:
            unprinted.setdefault(i, []).append(request_id)
        for i, state in issue.items():
            if i in results:
                continue
            pdfs = len(state["pdfs"])
            output_errors = state.get("output_errors", [])
            if i in unprinted:
                ids = ", ".join(unprinted[i])
                results[i] = ("중지", f"신청 {len(unprinted[i])}건(신청번호 {ids}) 출력 전 중단 - "
                              "재신청하지 말고 위택스 신청내역에서 직접 출력"
                              + (f", 저장된 PDF {pdfs}개" if pdfs else "")
                              + (" / " + " / ".join(output_errors) if output_errors else ""))
            elif output_errors:
                details = ([state["error"]] if state["error"] else []) + output_errors
                results[i] = (PRINT_CHECK_NEEDED, " / ".join(details)
                              + (f" (이미 저장된 PDF {pdfs}개)" if pdfs else ""))
            elif state["error"]:
                results[i] = ("실패", state["error"] + (f" (이미 저장된 PDF {pdfs}개)" if pdfs else ""))
            elif pdfs and state.get("count_note"):
                results[i] = (COUNT_CHECK_NEEDED,
                              f"{state['count_note']} · PDF {pdfs}개. {COUNT_CHECK_GUIDE}")
            elif pdfs:
                results[i] = ("완료", f"PDF {pdfs}개")
            # 신청도 PDF도 없이 중지된 사람은 결과에 넣지 않는다 -> "미처리"
            if state.get("count_note") and i in results and results[i][0] != COUNT_CHECK_NEEDED:
                status, detail = results[i]
                results[i] = (status, f"{detail} / {COUNT_CHECK_NEEDED}: {state['count_note']}")

    def _already_registered(self, bot, name, rrn) -> bool:
        """위임자 목록에 이미 있으면 True. 확인 자체가 실패하면(화면 변경 등) 예전처럼 등록을
        진행하도록 False를 돌려준다. 중지 요청은 그대로 올린다."""
        try:
            return bot.is_delegate_registered(name, rrn)
        except StopRequested:
            raise
        except Exception as e:
            self.log(f"위임 등록 여부를 확인하지 못해 등록을 진행합니다: {e}")
            return False

    def _register_batch(self, bot, people, results):
        """이미 등록된 사람은 빼고, 나머지를 한 서식으로 등록한다. 실패하면 사람마다 따로
        등록해 문제를 가려낸다."""
        todo = []
        confirmed = set()
        for i, person in enumerate(people):
            if self._already_registered(bot, person.name, person.rrn):
                confirmed.add(i)
                self.log(f"{person.name}: 이미 위임 등록됨 - 등록 건너뜀")
            else:
                todo.append((i, person))
        self.log(f"2단계: 위임자 {len(people)}명 중 이미 등록 {len(people) - len(todo)}명, "
                 f"신규 등록 {len(todo)}명")
        if not todo:
            return confirmed
        xlsx = make_delegate_excel_rows([(p.name, p.rrn) for _, p in todo])
        try:
            bot.register_delegate(xlsx)
            return confirmed
        except StopRequested:
            raise
        except Exception as e:
            if len(todo) == 1:
                results[todo[0][0]] = ("실패", f"위임자 등록: {e}")
                return confirmed
            self.log(f"일괄 등록 실패({e}) - 한 명씩 다시 등록합니다.")
        finally:
            self._delete_temp_excel(xlsx)
        for i, person in todo:
            try:
                self._register_with_temporary_excel(bot, person.name, person.rrn)
            except StopRequested:
                raise
            except Exception as e:
                results[i] = ("실패", f"위임자 등록: {e}")
                self.log(f"{person.name}: 위임자 등록 실패 - {e}")
        return confirmed

    def _finish_batch(self, people, source, results, stopped, fatal):
        done = sum(1 for status, _ in results.values() if status in ("완료", "발급 없음"))
        failed = [i for i, (status, _) in results.items() if status in ("실패", PRINT_CHECK_NEEDED)]
        issued_without_pdf = any(status == PRINT_CHECK_NEEDED for status, _ in results.values())
        unconfirmed = sum(status == "등록 결과 미확인" for status, _ in results.values())
        count_check = sum(status == "조회 건수 확인 필요" for status, _ in results.values())
        lines = []
        for i, person in enumerate(people):
            status, detail = results.get(i, ("미처리", ""))
            lines.append(f"{person.row}행 {person.name}: {status}" + (f" - {detail}" if detail else ""))
            self.log(lines[-1])
        complete = not stopped and fatal is None and done == len(people) and len(results) == len(people)
        if complete:
            try:
                source.unlink()
                tail = "명단 파일을 삭제했습니다."
            except OSError as exc:
                tail = f"명단 파일을 삭제하지 못했습니다. 직접 삭제해 주세요.\n{source} ({exc})"
        else:
            tail = ("실패하거나 처리하지 못했거나 확인이 필요한 사람이 있어 명단 파일을 남겨 두었습니다.\n"
                    "다시 실행하기 전에 완료된 행을 명단에서 지우세요(중복 발급 방지).")
            if issued_without_pdf:
                tail += "\n출력 확인이 필요한 행도 명단에서 지우고, 위택스에서 해당 신청번호로 확인·출력하세요."
            if count_check:
                tail += ("\n조회 건수 확인 필요인 행은 이미 신청한 항목이 있을 수 있습니다. 그대로 다시 실행하면 "
                         "중복 신청될 수 있으니, 명단에서 지우고 위택스에서 빠진 항목만 확인해 신청하세요.")
            if unconfirmed:
                tail += "\n등록 결과 미확인인 행은 위택스 위임자 목록에서 결과를 확인한 뒤 재실행 여부를 판단하세요."
        head = "일괄 처리가 중지되었습니다." if stopped else (
            f"일괄 처리를 중단했습니다: {fatal}" if fatal else "일괄 처리가 끝났습니다.")
        summary = f"{head}\n완료 {done}명 / 실패 {len(failed)}명 / 전체 {len(people)}명\n\n"
        if unconfirmed:
            summary += f"등록 결과 미확인 {unconfirmed}명\n\n"
        if count_check:
            summary += f"조회 건수 확인 필요 {count_check}명\n\n"
        shown = lines[:30] + ([f"... 외 {len(lines) - 30}명(진행 로그 참고)"] if len(lines) > 30 else [])
        msg = summary + "\n".join(shown) + "\n\n" + tail
        box = messagebox.showinfo if complete else messagebox.showwarning
        self.after(0, lambda: box("일괄 처리 결과", msg))

    def _issue(self, bot, name, rrn, selected, pdfs):
        """신청을 모두 낸 뒤 낸 순서대로 출력한다. 신청이 도중에 실패해도 이미 낸 신청은 출력하고
        원래 오류를 올린다."""
        submitted = []
        try:
            self._submit(bot, name, rrn, selected, submitted)
        except StopRequested:
            self._log_unprinted(name, submitted)
            raise
        except Exception:
            self._print_submitted(bot, name, submitted, pdfs)
            raise
        self._print_submitted(bot, name, submitted, pdfs)

    def _print_submitted(self, bot, name, submitted, pdfs):
        failures = []
        while submitted:
            request_id, label = submitted[0]
            try:
                pdfs.append(bot.print_request(request_id, name, label))
            except StopRequested:
                self._log_unprinted(name, submitted)
                raise
            except OfficialPrintError as exc:
                failures.append(str(exc))
                self.log(f"{name}: {exc}")
            submitted.pop(0)
        if failures:
            raise OfficialPrintError("\n".join(failures))

    def _log_unprinted(self, name, submitted):
        if submitted:
            self.log(f"{name}: 신청 {len(submitted)}건(신청번호 "
                     + ", ".join(rid for rid, _ in submitted)
                     + ")은 출력하지 못했습니다. 재신청하지 말고 위택스 신청내역에서 직접 출력하세요.")

    def _submit(self, bot, name, rrn, selected, submitted):
        """한 번에 신청한다. 위택스가 연도 간 체크를 유지하지 않으면 빠지는 항목이 없도록 연도마다
        새 화면에서 따로 신청한다. 신청마다 제출 직후 신청번호를 확정해 (신청번호, 이름표)를
        submitted에 더한다. 출력은 하지 않는다."""
        try:
            bot.issue_selected(selected)
        except SelectionNotRetained:
            self.log("연도별로 따로 신청합니다.")
        else:
            submitted.append((bot.confirm_submission(name), ""))
            return
        for year in sorted({it["year"] for it in selected}):
            # 앞서 한 체크가 화면 밖에 남아 있을 수 있으므로 매번 화면을 새로 연다.
            bot.reopen_target_search(name, rrn, self._ask_captcha)
            bot.issue_selected([it for it in selected if it["year"] == year])
            submitted.append((bot.confirm_submission(name), f"{year}년"))

    def _register_with_temporary_excel(self, bot, name, rrn):
        self.log("2단계: 엑셀 생성")
        xlsx = make_delegate_excel(name, rrn)
        try:
            bot.register_delegate(xlsx)
        finally:
            self._delete_temp_excel(xlsx)

    def _delete_temp_excel(self, xlsx):
        try:
            xlsx.unlink(missing_ok=True)
        except OSError as exc:
            self.log(f"위임자등록 임시 엑셀 삭제 실패: {xlsx} ({exc})")
            self.after(0, lambda path=xlsx: messagebox.showwarning(
                "임시 파일 삭제 실패", f"개인정보가 포함된 임시 엑셀을 직접 삭제해 주세요.\n{path}"))


# ----------------------------------------------------------------------------
# 화면 없이 여러 사람 처리 (AI 세션용, 결정 0014)
# ----------------------------------------------------------------------------
class _RunnerBot:
    """HeadlessRunner가 쓰는 WetaxBot 감싸개. 조회 결과를 로그에 남기고 select로 발급 대상을 고르며,
    저장한 PDF 경로를 사람별로 모은다. 나머지 호출은 그대로 WetaxBot으로 넘긴다."""

    def __init__(self, bot, runner):
        self._bot = bot
        self._runner = runner

    def __getattr__(self, attr):
        return getattr(self._bot, attr)

    def query_tax_items(self, name, rrn, years, wait_captcha):
        items = self._bot.query_tax_items(name, rrn, years, wait_captcha)
        log = self._runner.log
        RUN_LOG.hide_targets(items)       # 고르지 않은 항목의 주소도 파일에는 남기지 않는다
        for it in items:
            log(f"조회: {name} | {it.get('year')} | {it.get('세목명')} | {it.get('과세대상')} | "
                f"{it.get('관할')} | {it.get('부과년월')}")
        if self._runner.select is None:
            return items
        chosen = [it for it in items if self._runner.select(it)]
        log(f"{name}: 조회 {len(items)}건 중 발급 대상 {len(chosen)}건")
        return chosen

    def print_request(self, request_id, name, label=""):
        path = self._bot.print_request(request_id, name, label)
        self._runner.pdfs.setdefault(name, []).append(path)
        return path


class HeadlessRunner:
    """화면 없이 여러 사람의 위임 확인·등록과 과세증명서 발급을 처리한다(AI 세션용).

    [명단 엑셀로 일괄 실행]의 코드를 그대로 빌려 쓴다(결정 0009·0012·0014). 순서는
    전원 위임 확인·등록 → 사람마다 조회·신청만 → 출력은 낸 순서대로 나중에(미출력 신청이
    PENDING_PRINT_LIMIT건이 되면 가장 먼저 낸 것부터)다. 발급 안전 규칙도 같다.
    select(항목 dict -> bool)를 주면 조회된 과세내역 중 고른 것만 발급하고, 주지 않으면 일괄 실행처럼 전부 발급한다.
    결과와 로그에 주민번호를 쓰지 않는다."""

    _batch_worker = App._batch_worker
    _register_batch = App._register_batch
    _already_registered = App._already_registered
    _register_with_temporary_excel = App._register_with_temporary_excel
    _submit = App._submit
    _print_next = App._print_next
    _settle_issue_results = App._settle_issue_results

    def __init__(self, log, select=None, *, vault=None):
        self._screen_log = wrap_log_callback(log)
        self.select = select
        self._vault = vault
        self._active_vault = vault
        self._cert_item_ref = "cert"
        self.stop_event = threading.Event()
        self.bot = None
        self.pdfs = {}        # 이름 -> 이번 실행에서 저장한 PDF 경로들(낸 순서)
        self.result = None

    def log(self, msg):
        """호출자의 log로 넘기고, 같은 줄을 진행 기록 파일에도 남긴다."""
        safe_msg = mask_text(str(msg))
        notice = RUN_LOG.write(safe_msg)
        self._screen_log(safe_msg)
        if notice:
            self._screen_log(notice)

    @staticmethod
    def make_people(rows):
        """[(이름, 주민번호, [연도, ...]), ...] -> Person 목록. 번호(row)는 1부터 결과 표시에만 쓴다."""
        return [Person(i, str(name).strip(), normalize_rrn(str(rrn)), sorted({int(y) for y in years}))
                for i, (name, rrn, years) in enumerate(rows, start=1)]

    def run(self, people, *legacy_args, cert="default", do_delegate=True, do_issue=True, **legacy_kwargs):
        """people를 처리하고 결과를 돌려준다. 비밀번호는 인자로 받지 않고 내부에서 금고(→config.json 예비)로 읽는다.

        반환: {"results": [(번호, 이름, 상태, 설명), ...], "pdfs": {이름: [경로, ...]},
               "stopped": bool, "fatal": 오류 문구 또는 None, "exit_code": int}
        상태는 완료 / 발급 없음 / 등록 결과 미확인 / 신청 완료·출력 확인 필요 / 조회 건수 확인 필요 /
        실패 / 중지 / 미처리.
        등록만 요청한 경우는 결과 미확인, 기존 위임자 목록에서 확인한 경우만 완료다.
        종료코드 0은 일괄 실행의 종료를 뜻하므로 개별 results의 상태를 반드시 확인한다.
        미등록이면 fatal="NEED_LOGIN cert"(exit_code=3), 잠김이면 fatal="AUTH_BLOCKED cert"(exit_code=4).
        출력 확인이 필요하거나 출력 전에 중지된 신청은 위택스 신청내역에서 같은 신청번호로 확인·출력한다.
        조회 건수 확인 필요는 신청은 했지만 빠진 항목이 있을 수 있다는 뜻이다. 다시 실행하면 중복 신청될 수 있다."""
        forbidden_kw = {"pw", "password", "cert_password"}
        if legacy_args or (forbidden_kw & set(legacy_kwargs)):
            raise TypeError(
                "인증서 비밀번호는 인자로 받지 않습니다. "
                "로그인 금고(`py -3.12 -m jhvault card cert`)에 등록하세요."
            )
        if legacy_kwargs:
            unknown = ", ".join(sorted(legacy_kwargs))
            raise TypeError(f"HeadlessRunner.run()에 알 수 없는 인자가 전달되었습니다: {unknown}")

        people_list = list(people)
        RUN_LOG.begin(people_list)        # 로그인 정보가 없어 바로 끝나도 결과 줄에 이름이 나온다
        active_vault = self._vault if self._vault is not None else open_vault_or_none()
        self._active_vault = active_vault
        try:
            creds = resolve_cert_credentials(
                cert=cert,
                config_loader=load_config,
                unprotect_fn=_unprotect,
                vault=active_vault,
            )
        except CertCredentialError as exc:
            self.log(str(exc))
            self._finish_batch(people_list, None, {}, False, exc.protocol_line)
            return self.result

        self._cert_item_ref = creds.item_ref
        try:
            self._batch_worker(people_list, None, creds.password, creds.cert_index, do_delegate, do_issue)
        finally:
            if self.bot is not None:
                try:
                    self.bot.close()
                except Exception as exc:
                    self.log(f"브라우저 닫기 실패: {mask_text(exc)}")
        return self.result

    # -- App 대신 쓰는 화면 없는 도우미 -------------------------------------
    def _ensure_bot(self, pw, cert_index):
        if self.bot is None:
            self.bot = WetaxBot(
                self.log,
                wrap_secret(pw),
                cert_index,
                self.stop_event,
                cert_item_ref=self._cert_item_ref,
                vault=self._active_vault,
            )
            self.bot.start()
        return _RunnerBot(self.bot, self)

    def _ask_captcha(self):
        self.log("[사람 필요] 위택스 브라우저에 자동입력 방지문자 창이 떠 있습니다. "
                 "문자를 입력하고 확인을 누르면 이어서 진행합니다(최대 5분).")

    def _delete_temp_excel(self, xlsx):
        try:
            xlsx.unlink(missing_ok=True)
        except OSError as exc:
            self.log(f"위임자등록 임시 엑셀 삭제 실패 - 개인정보가 들어 있으니 직접 지우세요: {xlsx} ({exc})")

    def _finish_batch(self, people, source, results, stopped, fatal):
        rows = []
        for i, person in enumerate(people):
            status, detail = results.get(i, ("미처리", ""))
            safe_detail = mask_text(detail) if detail else ""
            rows.append((person.row, person.name, status, safe_detail))
            self.log(f"{person.row}번 {person.name}: {status}" + (f" - {safe_detail}" if safe_detail else ""))
        safe_fatal = mask_text(fatal) if fatal else None
        if safe_fatal and safe_fatal.startswith("NEED_LOGIN "):
            exit_code = EXIT_NEED_LOGIN
        elif safe_fatal and safe_fatal.startswith("AUTH_BLOCKED "):
            exit_code = EXIT_AUTH_BLOCKED
        elif safe_fatal is not None:
            exit_code = EXIT_ERROR
        else:
            exit_code = EXIT_OK
        self.result = {
            "results": rows,
            "pdfs": {k: list(v) for k, v in self.pdfs.items()},
            "stopped": stopped,
            "fatal": safe_fatal,
            "exit_code": exit_code,
        }

    def _reset_buttons(self):
        pass


if __name__ == "__main__":
    _crash_log = enable_crash_log()   # 프로세스가 끝날 때까지 열어 둔다
    App().mainloop()
