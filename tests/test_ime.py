"""Read the real Windows IME font back to catch composition-size regressions."""
import ctypes
import sys
import tkinter as tk
import unittest
from tkinter import font as tkfont
from ctypes import wintypes

from wetax.ime import LOGFONTW, sync_composition_font


@unittest.skipUnless(sys.platform == 'win32', 'Windows IME API')
class ImeTests(unittest.TestCase):
    def test_composition_font_matches_entry_at_multiple_scales(self):
        root = tk.Tk()
        root.withdraw()
        try:
            entry = tk.Entry(root)
            imm = ctypes.WinDLL('imm32')
            imm.ImmGetContext.argtypes = [wintypes.HWND]
            imm.ImmGetContext.restype = wintypes.HANDLE
            imm.ImmGetCompositionFontW.argtypes = [wintypes.HANDLE, ctypes.POINTER(LOGFONTW)]
            imm.ImmGetCompositionFontW.restype = wintypes.BOOL
            imm.ImmReleaseContext.argtypes = [wintypes.HWND, wintypes.HANDLE]
            imm.ImmReleaseContext.restype = wintypes.BOOL
            for pixels in (13, 20, 27):
                font = tkfont.Font(root, family='맑은 고딕', size=-pixels)
                entry.configure(font=font)
                entry.insert(0, '홍길동')
                self.assertTrue(sync_composition_font(entry, font))
                hwnd = root.winfo_id()
                context = imm.ImmGetContext(hwnd)
                self.assertTrue(context)
                try:
                    actual = LOGFONTW()
                    self.assertTrue(imm.ImmGetCompositionFontW(context, ctypes.byref(actual)))
                    self.assertEqual(actual.lfHeight, -pixels)
                    self.assertEqual(actual.lfFaceName, font.actual('family'))
                    self.assertEqual(entry.get(), '홍길동')
                finally:
                    imm.ImmReleaseContext(hwnd, context)
                entry.delete(0, 'end')
        finally:
            root.destroy()
