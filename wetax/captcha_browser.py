# -*- coding: utf-8 -*-
"""위택스 화면의 자동입력 방지문자(CAPTCHA)를 Playwright로 자동 처리한다.

"등기부등본 발급" 프로젝트(gov24/login.py)에서 쓰던 접근을 그대로 따른다:
  1. CAPTCHA 이미지를 화면에서 찾아 bytes로 뽑아낸다
     (선택자로 못 찾으면 '새로고침' 글자 주변 요소를 크기로 추정한다)
  2. captcha.CaptchaSolver 로 이미지를 문자열로 풀이한다(2CAPTCHA/PaddleOCR)
  3. 입력칸을 찾아 사람처럼(한 글자씩, blur 포함) 채운다
  4. [확인] 버튼을 눌러 검증을 트리거한다
  5. 실패하면 '새로고침'을 누르고 처음부터 다시 시도한다(성공하거나 최대
     횟수에 도달할 때까지)

위택스의 실제 CAPTCHA 마크업(고정 id 등)은 확인되지 않았으므로, gov24와
동일하게 "고정 선택자 우선 + 텍스트/크기 휴리스틱 폴백" 전략을 쓴다.
selenium이 아닌 Playwright API로 동일한 전략을 구현한다.
"""
import logging
import base64
from typing import Callable, Optional

from .captcha import CaptchaSolver

logger = logging.getLogger(__name__)

_MARK_ATTR = "data-wetax-captcha-target"

_IMAGE_SELECTORS = [
    'img[src*="captcha" i]', 'img[id*="captcha" i]', 'img[class*="captcha" i]',
    'canvas[id*="captcha" i]', 'canvas[class*="captcha" i]',
    '#imgCaptcha', '.captcha-image', 'img[alt*="captcha" i]',
    'img[id*="rand" i]', 'canvas[id*="rand" i]',
]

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
    const fallback = document.querySelector(
        'input[id*="captcha" i], input[name*="captcha" i], input[id*="userkey" i], ' +
        'input[id*="antiInput" i], input[id*="chkNum" i], input[id*="authNum" i]');
    if (fallback && visible(fallback)) {
        fallback.setAttribute(attr, '1');
        return true;
    }
    return false;
}
"""

_JS_CLICK_REFRESH = r"""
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

_JS_CLICK_CONFIRM = r"""
() => {
    const target = document.querySelector('[data-wetax-captcha-target]');
    if (target) {
        let sib = target.nextElementSibling;
        let count = 0;
        while (sib && count < 3) {
            const text = (sib.textContent || sib.value || '').trim();
            if (text.includes('확인') && sib.offsetParent !== null) {
                sib.click();
                return true;
            }
            sib = sib.nextElementSibling;
            count += 1;
        }
    }
    const candidates = Array.from(
        document.querySelectorAll('button, a, input[type=button], input[type=submit]'));
    const btn = candidates.find(
        b => (b.textContent || b.value || '').trim().includes('확인') && b.offsetParent !== null);
    if (btn) {
        btn.click();
        return true;
    }
    return false;
}
"""


def find_captcha_image(page) -> Optional[bytes]:
    """현재 화면에서 CAPTCHA 이미지를 bytes로 뽑아낸다."""
    for selector in _IMAGE_SELECTORS:
        loc = page.locator(selector).first
        try:
            if loc.count() == 0 or not loc.is_visible():
                continue
        except Exception:
            continue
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
            elif src.startswith("http"):
                try:
                    resp = page.context.request.get(src)
                    if resp.ok:
                        body = resp.body()
                        if len(body) > 200:
                            return body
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
        rect = page.evaluate(_JS_FIND_IMAGE_RECT)
    except Exception:
        rect = None
    if rect:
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


def find_captcha_input(page):
    """CAPTCHA 답을 입력할 칸을 찾아 Locator 로 반환. 못 찾으면 None."""
    try:
        marked = page.evaluate(_JS_MARK_INPUT)
    except Exception:
        marked = False
    if not marked:
        return None
    loc = page.locator(f"[{_MARK_ATTR}]")
    if loc.count() == 0:
        return None
    return loc.first


def click_captcha_refresh(page) -> bool:
    try:
        return bool(page.evaluate(_JS_CLICK_REFRESH))
    except Exception:
        return False


def click_captcha_confirm(page) -> bool:
    try:
        return bool(page.evaluate(_JS_CLICK_CONFIRM))
    except Exception:
        return False


def _looks_like_answer(answer: str) -> bool:
    return bool(answer) and answer.isalnum() and 4 <= len(answer) <= 8


def solve_and_fill_captcha(page, check_success: Callable[[], bool],
                           max_attempts: int = 15,
                           log: Callable[[str], None] = print,
                           check_stop: Callable[[], None] = lambda: None) -> bool:
    """CAPTCHA를 자동으로 풀어 입력하고 [확인]을 누른다.

    check_success(): 이 콜백이 True 를 반환하면(예: 조회 팝업의 다음 요소가
    보이면) 성공으로 보고 즉시 반환한다. 실패하면 '새로고침' 후 재시도한다.
    """
    solver = CaptchaSolver()
    available = solver.get_available_methods()
    if not available:
        log("사용 가능한 CAPTCHA 자동 풀이 방법이 없습니다 (2CAPTCHA/PaddleOCR 미설정).")
        return False

    log(f"CAPTCHA 자동 풀이 시작 (방법: {', '.join(available)}, 최대 {max_attempts}회 시도)")

    for attempt in range(1, max_attempts + 1):
        check_stop()
        if check_success():
            return True

        image_data = find_captcha_image(page)
        if not image_data:
            log(f"CAPTCHA 이미지를 찾지 못했습니다 (시도 {attempt}/{max_attempts})")
            click_captcha_refresh(page)
            page.wait_for_timeout(800)
            continue

        answer = solver.solve(image_data)
        if not answer or not _looks_like_answer(answer):
            log(f"CAPTCHA 인식 실패/이상값 '{answer}' (시도 {attempt}/{max_attempts})")
            click_captcha_refresh(page)
            page.wait_for_timeout(800)
            continue

        input_loc = find_captcha_input(page)
        if input_loc is None:
            log(f"CAPTCHA 입력칸을 찾지 못했습니다 (시도 {attempt}/{max_attempts})")
            click_captcha_refresh(page)
            page.wait_for_timeout(800)
            continue

        try:
            input_loc.fill("")
            input_loc.click()
            input_loc.press_sequentially(answer, delay=70)
            input_loc.press("Tab")
        except Exception as e:
            log(f"CAPTCHA 입력 오류: {e} (시도 {attempt}/{max_attempts})")
            click_captcha_refresh(page)
            page.wait_for_timeout(800)
            continue

        try:
            actual = input_loc.input_value()
        except Exception:
            actual = None
        if actual != answer:
            log(f"CAPTCHA 입력 확인 실패(실제:'{actual}') (시도 {attempt}/{max_attempts})")
            click_captcha_refresh(page)
            page.wait_for_timeout(800)
            continue

        log(f"CAPTCHA 입력 완료: {answer}")
        click_captcha_confirm(page)
        page.wait_for_timeout(1200)
        if check_success():
            log("CAPTCHA 자동 풀이 성공")
            return True

    log(f"CAPTCHA 자동 풀이 {max_attempts}회 모두 실패")
    return check_success()
