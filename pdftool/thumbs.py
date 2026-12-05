"""쪽 미리보기 그림(pypdfium2). Pillow 없이 PPM 바이트로 tkinter 에 넘긴다.

문서를 열 때마다 닫아서 원본 파일을 붙잡아 두지 않는다.
"""
from __future__ import annotations

import threading


def render_ppm(path: str, page_index: int, width_px: int) -> bytes:
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(path)
    try:
        page = pdf[page_index]
        try:
            w_pt, _h_pt = page.get_size()
            scale = max(0.05, width_px / max(1.0, w_pt))
            bitmap = page.render(scale=scale, rev_byteorder=True)
            try:
                return _to_ppm(bitmap)
            finally:
                bitmap.close()
        finally:
            page.close()
    finally:
        pdf.close()


def _to_ppm(bitmap) -> bytes:
    w, h, stride = bitmap.width, bitmap.height, bitmap.stride
    ch = getattr(bitmap, "n_channels", 3)
    raw = bytes(bitmap.buffer)
    if ch == 3 and stride == w * 3:
        body = raw[: w * h * 3]
    else:
        rows = []
        for y in range(h):
            row = raw[y * stride: y * stride + w * ch]
            if ch == 4:
                row = b"".join(row[i:i + 3] for i in range(0, len(row), 4))
            elif ch == 1:
                row = bytes(b for b in row for _ in range(3))
            rows.append(row)
        body = b"".join(rows)
    return f"P6 {w} {h} 255\n".encode("ascii") + body


class ThumbCache:
    """(경로, 쪽, 폭) → PPM 바이트. 그리기는 뒤에서 하고 다 되면 on_ready 를 부른다(화면 쪽에서 after 로 받기)."""

    def __init__(self, limit: int = 600):
        self._data: dict[tuple, bytes] = {}
        self._order: list[tuple] = []
        self._limit = limit
        self._lock = threading.Lock()
        self._jobs: list[tuple] = []
        self._busy = False
        self._gen = 0

    def get(self, key):
        with self._lock:
            return self._data.get(key)

    def cancel(self):
        with self._lock:
            self._jobs.clear()
            self._gen += 1

    def request(self, path, page, width, on_ready):
        key = (path, page, width)
        with self._lock:
            if key in self._data:
                return self._data[key]
            self._jobs.append((key, on_ready, self._gen))
            start = not self._busy
            self._busy = True
        if start:
            threading.Thread(target=self._run, daemon=True).start()
        return None

    def _run(self):
        while True:
            with self._lock:
                if not self._jobs:
                    self._busy = False
                    return
                key, cb, gen = self._jobs.pop(0)
                if gen != self._gen or key in self._data:
                    continue
            try:
                data = render_ppm(key[0], key[1], key[2])
            except Exception:
                data = b""
            with self._lock:
                self._data[key] = data
                self._order.append(key)
                while len(self._order) > self._limit:
                    self._data.pop(self._order.pop(0), None)
            try:
                cb(key, data)
            except Exception:
                pass
