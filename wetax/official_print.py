"""공식 뷰어의 인쇄 이미지를 Chrome으로 PDF화하고 저장 전에 검증한다."""

from contextlib import closing


# pdf.js는 초기화 때 window.print를 저장한 다음 자기 인쇄 함수로 바꾼다.
# 문서 시작 시 원래 함수만 감싸 두면 툴바의 인쇄 렌더링은 그대로 실행된다.
PRINT_INIT_SCRIPT = r"""(() => {
    if (window.__wetaxPrintJob) return;
    const nativePrint = window.print;
    const job = window.__wetaxPrintJob = {
        expected: 0,
        images: null,
        capture() {
            const nodes = Array.from(document.querySelectorAll('#printContainer img, #printContainer canvas'));
            if (nodes.length !== this.expected || nodes.some(node =>
                node instanceof HTMLImageElement ? !node.complete || !node.naturalWidth : !node.width || !node.height
            )) return;
            // 뷰어가 print() 반환 직후 컨테이너와 blob URL을 지울 수 있다.
            this.images = nodes.map(node => {
                if (node instanceof HTMLCanvasElement) return node.toDataURL('image/png');
                const canvas = document.createElement('canvas');
                canvas.width = node.naturalWidth;
                canvas.height = node.naturalHeight;
                canvas.getContext('2d').drawImage(node, 0, 0);
                return canvas.toDataURL('image/png');
            });
        },
    };
    window.print = function () {
        if (!job.expected) return nativePrint.apply(this, arguments);
        if (window.__wetaxPrintCalled) return;
        window.__wetaxPrintCalled = true;
        if (!document.querySelector('#printContainer img, #printContainer canvas')) {
            window.dispatchEvent(new Event('beforeprint'));
        }
        try {
            job.capture();
        } catch {
            job.failed = true;
        }
    };
})();"""


# A4 높이보다 0.1mm 작게 잡아 Chromium의 길이 반올림으로 쪽이 하나 더 생기지 않게 한다.
PRINT_HTML = """<!doctype html><meta charset="utf-8">
<style>
  @page { size: A4; margin: 0; }
  body { margin: 0; print-color-adjust: exact; }
  img { display: block; width: 210mm; height: 296.9mm; object-fit: contain; }
  img:not(:last-child) { break-after: page; }
</style><body></body>"""


class OfficialPrintError(RuntimeError):
    pass


def render_pdf(popup, context, check_stop, render_wait_sec, *, viewer_url_fragment):
    from playwright.sync_api import Error

    toolbar = None
    for _ in range(120):  # 최대 60초
        check_stop()
        viewers = [frame for frame in popup.frames if viewer_url_fragment in frame.url]
        if popup.main_frame not in viewers:
            viewers.append(popup.main_frame)
        expected = 0
        for viewer in viewers:
            try:
                expected = viewer.evaluate("""() => {
                    const app = window.PDFViewerApplication;
                    return app?.pdfDocument ? app.pagesCount : 0;
                }""")
            except Error:
                continue  # 뷰어 프레임이 로딩 중에 바뀔 수 있다.
            if type(expected) is int and expected > 0:
                break
        else:
            popup.wait_for_timeout(500)
            continue

        frames = (popup.main_frame,) if viewer == popup.main_frame else (viewer, popup.main_frame)
        for frame in frames:
            for selector in ("#printButton", "#print", "#secondaryPrintButton", "#secondaryPrint", "#btnPrint"):
                button = frame.locator(f"{selector}:visible")
                if button.count() == 1 and button.is_enabled():
                    toolbar = button
                    break
            if toolbar is not None:
                break
        if toolbar is not None:
            break
        popup.wait_for_timeout(500)
    else:
        raise OfficialPrintError("PDF 뷰어 또는 공식 프린터 버튼을 확인하지 못했습니다.")

    for frame in frames:
        armed = frame.evaluate("""expected => {
            if (!window.__wetaxPrintJob) return false;
            window.__wetaxPrintJob.expected = expected;
            return true;
        }""", expected)
        if not armed:
            raise OfficialPrintError("공식 프린터 버튼을 누르기 전에 인쇄 준비 상태를 확인하지 못했습니다.")
    check_stop()
    toolbar.click(timeout=3000)

    for _ in range(render_wait_sec * 4):
        check_stop()
        for frame in frames:
            result = frame.evaluate("""() => {
                const job = window.__wetaxPrintJob;
                if (!window.__wetaxPrintCalled || !job) return null;
                try {
                    if (!job.failed && !job.images) job.capture();
                } catch {
                    job.failed = true;
                }
                return {failed: job.failed === true, images: job.images};
            }""")
            if result and result["failed"]:
                raise OfficialPrintError("공식 인쇄 이미지를 읽지 못했습니다.")
            if result and result["images"]:
                return _print_images(popup, frame, context, result["images"], expected, check_stop)
        popup.wait_for_timeout(250)
    raise OfficialPrintError("공식 인쇄 이미지가 뷰어 쪽수만큼 준비되지 않았습니다.")


def _print_images(popup, frame, context, images, expected, check_stop):
    # 최상위 문서만 PDF화된다. 프레임 인쇄는 전용 탭에서, 최상위 인쇄는 팝업에서 한다.
    from_iframe = frame != popup.main_frame
    print_page = context.new_page() if from_iframe else popup
    try:
        print_page.goto("about:blank")
        print_page.set_content(PRINT_HTML)
        print_page.evaluate("""async images => {
            const pages = images.map(src => {
                const img = new Image();
                img.src = src;
                document.body.append(img);
                return img.decode();
            });
            await Promise.all(pages);
        }""", images)
        check_stop()
        data = print_page.pdf(format="A4", print_background=True, prefer_css_page_size=True)
        validate_pdf(data, expected, check_stop)
        return data
    finally:
        if from_iframe:
            print_page.close()


def validate_pdf(data: bytes, expected_pages: int, check_stop):
    if not data.startswith(b"%PDF-"):
        raise OfficialPrintError("인쇄 결과가 PDF 형식이 아닙니다.")
    try:
        import pypdfium2 as pdfium
    except ImportError:
        raise OfficialPrintError("PDF 검증 도구가 필요합니다. 설치 안내의 pypdfium2를 설치해 주세요.") from None
    try:
        with pdfium.PdfDocument(data) as pdf:
            if len(pdf) != expected_pages:
                raise OfficialPrintError("인쇄 결과의 쪽수가 뷰어의 쪽수와 다릅니다.")
            for number, page in enumerate(pdf, 1):
                with closing(page):
                    check_stop()
                    width, height = page.get_size()
                    if abs(width - 595.28) > 1 or abs(height - 841.89) > 1:
                        raise OfficialPrintError(f"인쇄 결과 {number}쪽의 크기가 A4와 다릅니다.")
                    with closing(page.render(force_bitmap_format=pdfium.raw.FPDFBitmap_Gray)) as bitmap:
                        pixels = bytes(bitmap.buffer)
                        if all(pixels[row:row + bitmap.width].strip(b"\xff") == b""
                               for row in range(0, len(pixels), bitmap.stride)):
                            raise OfficialPrintError(f"인쇄 결과 {number}쪽이 빈 쪽입니다.")
    except pdfium.PdfiumError:
        raise OfficialPrintError("인쇄 결과 PDF를 열거나 그릴 수 없습니다.") from None
