# -*- coding: utf-8 -*-
"""위택스 화면의 자동입력 방지문자(CAPTCHA)를 Playwright로 자동 처리한다.

흐름(정부24 자동 발급 프로그램의 방식을 그대로 따른다):
  1. CAPTCHA 이미지를 화면에서 찾아 bytes로 뽑아낸다
  2. captcha.CaptchaSolver 로 이미지를 문자열로 풀이한다(2CAPTCHA/PaddleOCR/ddddocr)
  3. 입력칸을 찾아 사람처럼(한 글자씩) 채운다
  4. [확인] 버튼을 눌러 검증을 트리거한다
  5. 실패하면 '새로고침'을 누르고 처음부터 다시 시도한다(성공하거나 최대
     횟수에 도달할 때까지)

위택스 CAPTCHA 마크업(실측, /etq/etp/epi/E070101M01.do 등 공통 컴포넌트):

    <div class="captcha-area">
      <div class="top">
        <div class="img-area"><img id="captchaImage" src="/etq/captcha/image.do"></div>
        <div class="btn-area">
          <button id="btnCaptchaRefresh">새로고침</button>
          <button id="btnCaptchaVoice">음성듣기</button>
        </div>
      </div>
      <input id="captchaAnswer" type="text">
    </div>

  - 정답은 숫자 6자리. 새로고침은 img src를 `/etq/captcha/image.do?<uxid>`로 바꾸고
    입력칸을 비운다.
  - **이미지 src를 다시 내려받으면 안 된다.** /etq/captcha/image.do 는 요청할 때마다
    새 CAPTCHA를 만들어 세션에 저장하므로, 화면에 보이는 것과 다른 문제를 풀게 된다.
    화면에 그려진 요소를 그대로 스크린샷해서 푼다.
  - 틀리면 cfAlert -> 브라우저 기본 alert("자동입력방지문자(이)가 올바르지 않습니다")
    또는 레이어 팝업(#divAlertPop)이 뜬다.

고정 id로 못 찾는 화면(팝업/iframe 등)을 위해 '새로고침' 글자 주변 요소를 크기로
추정하는 휴리스틱을 폴백으로 둔다.
"""
import base64
import logging
from typing import Callable, List, Optional

from .captcha import get_solver, is_valid_answer, python_version_hint

logger = logging.getLogger(__name__)

_MARK_ATTR = "data-wetax-captcha-target"

# 실측 위택스 선택자를 앞에, 일반적인 패턴을 뒤에 둔다.
_IMAGE_SELECTORS = [
    '#captchaImage', '.captcha-area .img-area img', '.captcha-area img',
    'img[src*="captcha" i]', 'img[id*="captcha" i]', 'img[class*="captcha" i]',
    'canvas[id*="captcha" i]', 'canvas[class*="captcha" i]',
    '#imgCaptcha', '.captcha-image', 'img[alt*="captcha" i]',
    'img[id*="rand" i]', 'canvas[id*="rand" i]',
]
_INPUT_SELECTORS = [
    '#captchaAnswer', '.captcha-area input[type="text"]', '.captcha-area input:not([type])',
    'input[id*="captcha" i]', 'input[name*="captcha" i]', 'input[id*="userkey" i]',
    'input[id*="antiInput" i]', 'input[id*="chkNum" i]', 'input[id*="authNum" i]',
]
_REFRESH_SELECTORS = [
    '#btnCaptchaRefresh', '.captcha-area .btn-area button:has-text("새로고침")',
    '.captcha-area button:has-text("새로고침")', '.captcha-area a:has-text("새로고침")',
]

_ALERT_KEYWORDS = ("올바르지", "일치하지", "틀렸", "자동입력", "방지문자", "captcha")

# 후보 element -> bounding rect (JS). '새로고침' 글자 바로 앞 형제 요소를
# 최우선으로 보되, 없으면 폭 100~320 / 높이 35~100 범위의 leaf 요소를 찾는다.
_JS_FIND_IMAGE_RECT = r"""
() => {
    const nonCaptcha = new Set(['input','button','a','select','textarea','label',
                                 'script','style','option','form','body','html']);
    function visible(el) {
        const s = getComputedStyle(el);
        return s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity !== 0
            && el.offsetParent !== null;
    }
    function plausible(el) {
        if (nonCaptcha.has(el.tagName.toLowerCase())) return false;
        if (!visible(el)) return false;
        const r = el.getBoundingClientRect();
        if (!(r.width >= 90 && r.width <= 320 && r.height >= 30 && r.height <= 100)) return false;
        if (el.querySelector('input,button,textarea')) return false;
        return true;
    }
    const all = Array.from(document.querySelectorAll('body *'));
    const leaves = all.filter(el => el.textContent && el.textContent.includes('새로고침') &&
        !Array.from(el.children).some(c => c.textContent && c.textContent.includes('새로고침')));
    for (const leaf of leaves) {
        let node = leaf;
        for (let i = 0; i < 4 && node; i++) {
            const sib = node.previousElementSibling;
            if (sib) {
                if (plausible(sib)) {
                    const r = sib.getBoundingClientRect();
                    return {x: r.x, y: r.y, width: r.width, height: r.height, tag: sib.tagName.toLowerCase()};
                }
                for (const inner of sib.querySelectorAll('*')) {
                    if (plausible(inner)) {
                        const r = inner.getBoundingClientRect();
                        return {x: r.x, y: r.y, width: r.width, height: r.height, tag: inner.tagName.toLowerCase()};
                    }
                }
            }
            node = node.parentElement;
        }
    }
    for (const el of all) {
        if (plausible(el)) {
            const r = el.getBoundingClientRect();
            return {x: r.x, y: r.y, width: r.width, height: r.height, tag: el.tagName.toLowerCase()};
        }
    }
    return null;
}
"""

_JS_MARK_INPUT = r"""
() => {
    const attr = 'data-wetax-captcha-target';
    document.querySelectorAll('[' + attr + ']').forEach(e => e.removeAttribute(attr));
    function isTextInput(el) {
        return el.tagName === 'INPUT' && (!el.type || ['text', 'tel', 'number'].includes(el.type));
    }
    function visible(el) {
        return el.offsetParent !== null;
    }
    const all = Array.from(document.querySelectorAll('body *'));
    const leaves = all.filter(el => el.textContent && el.textContent.includes('새로고침') &&
        !Array.from(el.children).some(c => c.textContent && c.textContent.includes('새로고침')));
    for (const leaf of leaves) {
        let node = leaf;
        for (let i = 0; i < 5 && node; i++) {
            let sib = node.nextElementSibling;
            let count = 0;
            while (sib && count < 3) {
                if (isTextInput(sib) && visible(sib)) {
                    sib.setAttribute(attr, '1');
                    return true;
                }
                const inp = sib.querySelector('input[type="text"], input:not([type])');
                if (inp && visible(inp)) {
                    inp.setAttribute(attr, '1');
                    return true;
                }
                sib = sib.nextElementSibling;
                count += 1;
            }
            node = node.parentElement;
        }
    }
    return false;
}
"""

_JS_CLICK_REFRESH_HEURISTIC = r"""
() => {
    const all = Array.from(document.querySelectorAll('body *'));
    const leaves = all.filter(el => el.textContent && el.textContent.includes('새로고침') &&
        !Array.from(el.children).some(c => c.textContent && c.textContent.includes('새로고침')));
    for (const leaf of leaves) {
        let node = leaf;
        for (let i = 0; i < 4 && node; i++) {
            if (node.offsetParent !== null) {
                node.click();
                return true;
            }
            node = node.parentElement;
        }
    }
    return false;
}
"""

# 입력칸(마킹된 요소)에서 조상 방향으로 올라가며 가장 가까운 [확인]/[조회]/[검색] 버튼을
# 누른다. 새로고침/음성듣기 버튼은 제외한다. 조상에서 못 찾으면 화면에 보이는
# 글자가 정확히 '확인'인 버튼을 마지막으로 시도한다.
_JS_CLICK_CONFIRM = r"""
() => {
    const attr = 'data-wetax-captcha-target';
    const target = document.querySelector('[' + attr + ']');
    const skip = /새로고침|음성|듣기|닫기|취소/;
    const want = /^(확인|조회|검색|입력|확인하기|검증)$/;
    const visible = el => el.offsetParent !== null;
    const label = el => (el.textContent || el.value || '').replace(/\s+/g, '').trim();
    const buttons = el => Array.from(el.querySelectorAll('button, a, input[type=button], input[type=submit]'));
    if (target) {
        let node = target.parentElement;
        for (let depth = 0; depth < 6 && node && node !== document.body; depth++) {
            const found = buttons(node).find(b => visible(b) && !skip.test(label(b)) && want.test(label(b)));
            if (found) { found.click(); return 'ancestor'; }
            node = node.parentElement;
        }
    }
    const exact = buttons(document).find(b => visible(b) && label(b) === '확인');
    if (exact) { exact.click(); return 'global'; }
    return null;
}
"""

# 위택스 레이어 알림(#divAlertPop 등)이 떠 있으면 문구를 읽고 [확인]으로 닫는다.
_JS_DISMISS_ALERT_LAYER = r"""
() => {
    const visible = el => el.getClientRects().length > 0 &&
        getComputedStyle(el).visibility !== 'hidden';
    const layers = Array.from(document.querySelectorAll('#divAlertPop, .layer-info, .layer-alert, [role=alertdialog]'))
        .filter(visible);
    for (const layer of layers) {
        const msg = (layer.querySelector('.msg') || layer).textContent.replace(/\s+/g, ' ').trim();
        const btn = Array.from(layer.querySelectorAll('a, button')).find(b => visible(b) && /확인|닫기/.test(b.textContent));
        if (btn) btn.click();
        return msg;
    }
    return null;
}
"""


# ----------------------------------------------------------------------------
# 탐색 범위(메인 프레임 + iframe)
# ----------------------------------------------------------------------------
def _scopes(page) -> List:
    """CAPTCHA를 찾아볼 범위: 메인 페이지 먼저, 그다음 각 iframe."""
    scopes = [page]
    try:
        main = page.main_frame
        for frame in page.frames:
            if frame is not main:
                scopes.append(frame)
    except Exception:
        pass
    return scopes


def _first_visible(scope, selectors: List[str]):
    for selector in selectors:
        try:
            loc = scope.locator(selector).first
            if loc.count() and loc.is_visible():
                return loc
        except Exception:
            continue
    return None


def find_captcha_scope(page):
    """CAPTCHA 입력칸이 보이는 페이지/프레임을 돌려준다. 못 찾으면 메인 페이지."""
    for scope in _scopes(page):
        if _first_visible(scope, _INPUT_SELECTORS) is not None:
            return scope
    for scope in _scopes(page):
        if _first_visible(scope, _IMAGE_SELECTORS) is not None:
            return scope
    return page


# ----------------------------------------------------------------------------
# 이미지 / 입력칸 / 버튼
# ----------------------------------------------------------------------------
def find_captcha_image(scope) -> Optional[bytes]:
    """현재 화면에서 CAPTCHA 이미지를 bytes로 뽑아낸다.

    화면에 그려진 요소를 스크린샷하는 것이 원칙이다. src를 다시 요청하면 서버가
    새 CAPTCHA를 발급해 화면과 어긋나므로 절대 내려받지 않는다(data: URI만 예외).
    """
    loc = _first_visible(scope, _IMAGE_SELECTORS)
    if loc is not None:
        try:
            tag = (loc.evaluate("el => el.tagName") or "").lower()
        except Exception:
            tag = ""
        if tag == "canvas":
            try:
                data_url = loc.evaluate("el => el.toDataURL('image/png')")
                if data_url and data_url.startswith("data:"):
                    return base64.b64decode(data_url.split(",", 1)[1])
            except Exception:
                pass
        elif tag == "img":
            try:
                src = loc.get_attribute("src") or ""
            except Exception:
                src = ""
            if src.startswith("data:"):
                try:
                    return base64.b64decode(src.split(",", 1)[1])
                except Exception:
                    pass
            try:
                # 이미지가 아직 로딩 중이면 빈 화면을 찍게 되므로 완료를 잠깐 기다린다
                loc.evaluate(
                    "el => el.complete ? null : new Promise(r => { el.onload = el.onerror = r; setTimeout(r, 2000); })")
            except Exception:
                pass
        try:
            image_data = loc.screenshot()
            if image_data and len(image_data) > 200:
                logger.debug(f"CAPTCHA 이미지 캡처 성공(선택자 screenshot, {len(image_data)} bytes)")
                return image_data
        except Exception:
            pass

    try:
        rect = scope.evaluate(_JS_FIND_IMAGE_RECT)
    except Exception:
        rect = None
    if rect:
        page = getattr(scope, "page", None) or scope
        try:
            image_data = page.screenshot(clip={
                "x": rect["x"], "y": rect["y"],
                "width": rect["width"], "height": rect["height"],
            })
            if image_data and len(image_data) > 200:
                logger.debug(f"CAPTCHA 이미지 캡처 성공(휴리스틱, {len(image_data)} bytes)")
                return image_data
        except Exception as e:
            logger.debug(f"휴리스틱 캡처 실패: {e}")
    return None


def find_captcha_input(scope):
    """CAPTCHA 답을 입력할 칸을 찾아 Locator 로 반환. 못 찾으면 None."""
    loc = _first_visible(scope, _INPUT_SELECTORS)
    if loc is not None:
        try:
            scope.evaluate(
                f"() => document.querySelectorAll('[{_MARK_ATTR}]').forEach(e => e.removeAttribute('{_MARK_ATTR}'))")
            loc.evaluate(f"el => el.setAttribute('{_MARK_ATTR}', '1')")
        except Exception:
            pass
        return loc
    try:
        marked = scope.evaluate(_JS_MARK_INPUT)
    except Exception:
        marked = False
    if not marked:
        return None
    loc = scope.locator(f"[{_MARK_ATTR}]")
    if loc.count() == 0:
        return None
    return loc.first


def _image_signature(scope) -> Optional[str]:
    loc = _first_visible(scope, _IMAGE_SELECTORS)
    if loc is None:
        return None
    try:
        return loc.evaluate("el => el.tagName === 'IMG' ? (el.currentSrc || el.src || '') : null")
    except Exception:
        return None


def click_captcha_refresh(scope, wait_ms: int = 3000) -> bool:
    """'새로고침'을 누르고 새 이미지가 뜰 때까지(가능하면) 기다린다."""
    before = _image_signature(scope)
    clicked = False
    loc = _first_visible(scope, _REFRESH_SELECTORS)
    if loc is not None:
        try:
            loc.evaluate("el => el.click()")
            clicked = True
        except Exception:
            try:
                loc.click()
                clicked = True
            except Exception:
                pass
    if not clicked:
        try:
            clicked = bool(scope.evaluate(_JS_CLICK_REFRESH_HEURISTIC))
        except Exception:
            clicked = False
    if not clicked:
        return False

    page = getattr(scope, "page", None) or scope
    waited = 0
    while waited < wait_ms:
        page.wait_for_timeout(200)
        waited += 200
        after = _image_signature(scope)
        if before is None or after is None or after != before:
            break
    # src가 바뀐 뒤 실제 그림이 내려오는 시간을 조금 더 준다
    page.wait_for_timeout(500)
    return True


def click_captcha_confirm(scope, input_loc=None) -> bool:
    """입력 옆 [확인]을 누른다. 버튼이 없으면 입력칸에서 Enter를 친다."""
    try:
        how = scope.evaluate(_JS_CLICK_CONFIRM)
    except Exception:
        how = None
    if how:
        logger.debug(f"CAPTCHA 확인 버튼 클릭({how})")
        return True
    if input_loc is not None:
        try:
            input_loc.press("Enter")
            return True
        except Exception:
            pass
    return False


def dismiss_alert_layer(scope) -> Optional[str]:
    """위택스 레이어 알림이 떠 있으면 닫고 그 문구를 돌려준다."""
    try:
        return scope.evaluate(_JS_DISMISS_ALERT_LAYER)
    except Exception:
        return None


def _looks_like_answer(answer: Optional[str]) -> bool:
    return is_valid_answer(answer)


# ----------------------------------------------------------------------------
# 전체 흐름
# ----------------------------------------------------------------------------
def solve_and_fill_captcha(page, check_success: Callable[[], bool],
                           max_attempts: int = 15,
                           log: Callable[[str], None] = print,
                           check_stop: Callable[[], None] = lambda: None,
                           success_wait_ms: int = 4000) -> bool:
    """CAPTCHA를 자동으로 풀어 입력하고 [확인]을 누른다.

    check_success(): 이 콜백이 True 를 반환하면(예: 조회 팝업의 다음 요소가
    보이면) 성공으로 보고 즉시 반환한다. 실패하면 '새로고침' 후 재시도한다.
    """
    solver = get_solver()
    available = solver.get_available_methods()
    if not available:
        log("사용 가능한 CAPTCHA 자동 풀이 방법이 없습니다 (2CAPTCHA/PaddleOCR/ddddocr 미설정). "
            + python_version_hint())
        return False

    log(f"CAPTCHA 자동 풀이 시작 (방법: {', '.join(available)}, 최대 {max_attempts}회 시도)")

    # 틀렸을 때 뜨는 브라우저 alert 문구를 받아 둔다(다른 핸들러가 있어도 같이 동작)
    dialogs: List[str] = []

    def _on_dialog(dialog):
        dialogs.append(dialog.message or "")
        try:
            dialog.accept()
        except Exception:
            pass

    try:
        page.on("dialog", _on_dialog)
    except Exception:
        pass

    def _retry(reason: str, attempt: int, scope) -> None:
        log(f"{reason} (시도 {attempt}/{max_attempts})")
        _dismiss_alerts()
        check_stop()
        if not click_captcha_refresh(scope):
            page.wait_for_timeout(800)

    def _dismiss_alerts() -> Optional[str]:
        # CAPTCHA는 iframe 안에, 오류 알림은 부모 페이지에 뜰 수도 있다.
        message = None
        for alert_scope in _scopes(page):
            current = dismiss_alert_layer(alert_scope)
            if current:
                message = current
        return message

    try:
        for attempt in range(1, max_attempts + 1):
            check_stop()
            if check_success():
                return True

            scope = find_captcha_scope(page)
            dialogs.clear()
            _dismiss_alerts()

            image_data = find_captcha_image(scope)
            if not image_data:
                _retry("CAPTCHA 이미지를 찾지 못했습니다", attempt, scope)
                continue

            answer = solver.solve(image_data)
            if not _looks_like_answer(answer):
                _retry(f"CAPTCHA 인식 실패/이상값 '{answer}'", attempt, scope)
                continue

            input_loc = find_captcha_input(scope)
            if input_loc is None:
                _retry("CAPTCHA 입력칸을 찾지 못했습니다", attempt, scope)
                continue

            try:
                input_loc.fill("")
                input_loc.click()
                input_loc.press_sequentially(answer, delay=70)
            except Exception as e:
                _retry(f"CAPTCHA 입력 오류: {e}", attempt, scope)
                continue

            try:
                actual = input_loc.input_value()
            except Exception:
                actual = None
            if actual != answer:
                try:
                    input_loc.fill(answer)
                    actual = input_loc.input_value()
                except Exception:
                    pass
            if actual != answer:
                _retry(f"CAPTCHA 입력 확인 실패(실제:'{actual}')", attempt, scope)
                continue

            log(f"CAPTCHA 입력 완료: {answer}")
            check_stop()
            if not click_captcha_confirm(scope, input_loc):
                log("CAPTCHA 확인 버튼을 찾지 못해 Enter 입력으로 대신했습니다")

            waited = 0
            failed_msg = None
            while waited < success_wait_ms:
                check_stop()
                page.wait_for_timeout(250)
                waited += 250
                if check_success():
                    log("CAPTCHA 자동 풀이 성공")
                    return True
                layer_msg = _dismiss_alerts()
                msg = layer_msg or (dialogs[-1] if dialogs else None)
                if msg and any(k in msg for k in _ALERT_KEYWORDS):
                    failed_msg = msg
                    break

            if check_success():
                log("CAPTCHA 자동 풀이 성공")
                return True
            _retry(f"CAPTCHA 검증 실패: {failed_msg or '응답 없음'}", attempt, scope)
    finally:
        try:
            page.remove_listener("dialog", _on_dialog)
        except Exception:
            pass

    log(f"CAPTCHA 자동 풀이 {max_attempts}회 모두 실패")
    return check_success()
