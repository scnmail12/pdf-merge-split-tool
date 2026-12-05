"""윈도우 탐색기에서 파일을 끌어 놓기(추가 꾸러미 없이 ctypes 로). 안 되면 조용히 꺼진다."""
from __future__ import annotations

import os

_KEEP = []  # 창 처리 함수가 쓰레기로 치워지지 않게 붙들어 둔다


def enable(root, callback) -> bool:
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        shell32 = ctypes.windll.shell32
        WM_DROPFILES = 0x0233
        GWLP_WNDPROC = -4
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                     wintypes.LPARAM)
        user32.CallWindowProcW.restype = LRESULT
        user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                           wintypes.WPARAM, wintypes.LPARAM]
        set_long = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
        set_long.restype = ctypes.c_void_p
        set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        shell32.DragQueryFileW.restype = wintypes.UINT
        shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR,
                                           wintypes.UINT]
        shell32.DragFinish.argtypes = [wintypes.HANDLE]
        shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]

        root.update_idletasks()
        hwnd = int(root.wm_frame(), 16)
        old = [None]

        def proc(h, msg, wp, lp):
            if msg == WM_DROPFILES:
                files = []
                try:
                    n = shell32.DragQueryFileW(wp, 0xFFFFFFFF, None, 0)
                    for i in range(n):
                        size = shell32.DragQueryFileW(wp, i, None, 0) + 1
                        buf = ctypes.create_unicode_buffer(size)
                        shell32.DragQueryFileW(wp, i, buf, size)
                        files.append(buf.value)
                finally:
                    shell32.DragFinish(wp)
                if files:
                    root.after(0, lambda f=files: callback(f))
                return 0
            return user32.CallWindowProcW(old[0], h, msg, wp, lp)

        cb = WNDPROC(proc)
        _KEEP.append(cb)
        old[0] = set_long(hwnd, GWLP_WNDPROC, ctypes.cast(cb, ctypes.c_void_p))
        shell32.DragAcceptFiles(hwnd, True)
        return True
    except Exception:
        return False
