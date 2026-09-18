"""Keep Windows IME composition text at the Tk input's font size."""
import ctypes
import sys
from ctypes import wintypes


class LOGFONTW(ctypes.Structure):
    _fields_ = [
        (name, wintypes.LONG) for name in
        ('lfHeight', 'lfWidth', 'lfEscapement', 'lfOrientation', 'lfWeight')
    ] + [
        (name, wintypes.BYTE) for name in
        ('lfItalic', 'lfUnderline', 'lfStrikeOut', 'lfCharSet',
         'lfOutPrecision', 'lfClipPrecision', 'lfQuality', 'lfPitchAndFamily')
    ] + [('lfFaceName', wintypes.WCHAR * 32)]


def sync_composition_font(widget, font):
    if sys.platform != 'win32':
        return False
    imm = ctypes.WinDLL('imm32')
    imm.ImmGetContext.argtypes = [wintypes.HWND]
    imm.ImmGetContext.restype = wintypes.HANDLE
    imm.ImmSetCompositionFontW.argtypes = [wintypes.HANDLE, ctypes.POINTER(LOGFONTW)]
    imm.ImmSetCompositionFontW.restype = wintypes.BOOL
    imm.ImmReleaseContext.argtypes = [wintypes.HWND, wintypes.HANDLE]
    imm.ImmReleaseContext.restype = wintypes.BOOL

    spec = font.actual()
    size = int(font.cget('size'))
    pixels = -size if size < 0 else round(size * widget.winfo_fpixels('1i') / 72)
    native_font = LOGFONTW()
    native_font.lfHeight = -max(1, pixels)
    native_font.lfWeight = 700 if spec['weight'] == 'bold' else 400
    native_font.lfItalic = spec['slant'] == 'italic'
    native_font.lfUnderline = bool(spec['underline'])
    native_font.lfStrikeOut = bool(spec['overstrike'])
    native_font.lfCharSet = 1  # DEFAULT_CHARSET: map using the selected font.
    native_font.lfFaceName = spec['family'][:31]

    # Tk 8.6 positions its composition window on the toplevel HWND.
    # https://github.com/tcltk/tk/blob/core-8-6-branch/win/tkWinX.c
    hwnd = widget.winfo_toplevel().winfo_id()
    context = imm.ImmGetContext(hwnd)
    if not context:
        return False
    try:
        # https://learn.microsoft.com/windows/win32/api/immdev/nf-immdev-immsetcompositionfontw
        return bool(imm.ImmSetCompositionFontW(context, ctypes.byref(native_font)))
    finally:
        imm.ImmReleaseContext(hwnd, context)
