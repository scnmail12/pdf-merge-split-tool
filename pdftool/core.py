"""AI PDF 도구 알맹이: 합치기·빼내기·북마크·원본 보호.

원본 PDF 는 읽기만 한다. 결과는 늘 새 파일로, 임시 파일에 쓴 뒤 이름을 바꾸고,
저장 뒤 다시 열어 쪽 수·북마크 수를 대조한다. 인터넷·AI 로 보내지 않는다.
"""
from __future__ import annotations

import datetime as _dt
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import Destination

__all__ = [
    "PdfToolError", "FileInfo", "MergeItem", "SaveResult",
    "parse_pages", "format_pages", "inspect_pdf", "merge_pdfs", "extract_pages",
    "default_merge_name", "extract_name", "unique_path", "split_ranges",
]


class PdfToolError(Exception):
    """화면에 그대로 보여 줄 한국어 오류."""


# ---------------------------------------------------------------- 쪽 범위

_ALL_WORDS = {"", "전체", "all", "*"}


def parse_pages(spec: str | None, page_count: int) -> list[int]:
    """'1-3, 7' 같은 글을 0부터 세는 쪽 번호 목록으로 바꾼다. 빈칸·'전체'는 모든 쪽.

    적은 순서를 지킨다(7, 1-3 이면 7,1,2,3). '5-3' 처럼 거꾸로 쓰면 5,4,3.
    """
    text = (spec or "").strip()
    if text.lower() in _ALL_WORDS or re.fullmatch(r"전체\s*\(\s*\d+\s*\)", text):
        return list(range(page_count))
    text = text.replace("~", "-").replace("–", "-").replace("，", ",").replace("쪽", "")
    pages: list[int] = []
    for part in re.split(r"[,\s]+", text):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            raise PdfToolError(f"쪽 번호를 읽을 수 없습니다: '{part}' (예: 1-3, 7)")
        a = int(m.group(1))
        b = int(m.group(2)) if m.group(2) else a
        for n in (a, b):
            if n < 1 or n > page_count:
                raise PdfToolError(f"{n}쪽은 없습니다 (이 파일은 {page_count:,}쪽)")
        step = 1 if b >= a else -1
        pages.extend(i - 1 for i in range(a, b + step, step))
    if not pages:
        raise PdfToolError("고른 쪽이 없습니다")
    return pages


def split_ranges(pages: list[int]) -> list[list[int]]:
    """이어진 쪽끼리 묶는다: [0,1,2,6] → [[0,1,2],[6]]."""
    groups: list[list[int]] = []
    for p in pages:
        if groups and p == groups[-1][-1] + 1:
            groups[-1].append(p)
        else:
            groups.append([p])
    return groups


def format_pages(pages: list[int]) -> str:
    """0부터 센 쪽 목록을 '1-3,7' 꼴 글로."""
    out = []
    for g in split_ranges(pages):
        out.append(f"{g[0] + 1}" if len(g) == 1 else f"{g[0] + 1}-{g[-1] + 1}")
    return ",".join(out)


# ---------------------------------------------------------------- 파일 살피기

@dataclass
class FileInfo:
    path: str
    pages: int = 0
    bookmarks: int = 0
    encrypted: bool = False
    broken: str = ""        # 망가진 까닭(비어 있으면 정상)
    signed: bool = False

    @property
    def usable(self) -> bool:
        return not self.encrypted and not self.broken

    @property
    def status(self) -> str:
        if self.broken:
            return "열 수 없음 — 망가진 파일"
        if self.encrypted:
            return "암호 걸림 — 빼고 진행"
        if self.signed:
            return "전자서명 — 합치면 서명 효력 없음"
        if self.bookmarks:
            return f"확인됨 · 원본 북마크 {self.bookmarks:,}"
        return "확인됨"


def _count_outline(outline) -> int:
    n = 0
    for item in outline:
        n += _count_outline(item) if isinstance(item, list) else 1
    return n


def _has_signature(reader: PdfReader) -> bool:
    try:
        root = reader.trailer["/Root"]
        acro = root.get("/AcroForm")
        if acro is None:
            return False
        acro = acro.get_object()
        stack = list(acro.get("/Fields") or [])
        seen = 0
        while stack and seen < 5000:
            seen += 1
            f = stack.pop().get_object()
            if f.get("/FT") == "/Sig" and f.get("/V") is not None:
                return True
            stack.extend(f.get("/Kids") or [])
        return False
    except Exception:
        return False


def _open(path: str) -> PdfReader:
    return PdfReader(path, strict=False)


def inspect_pdf(path: str) -> FileInfo:
    info = FileInfo(path=str(path))
    try:
        reader = _open(path)
    except Exception as exc:  # 머리말이 깨졌거나 PDF 가 아님
        info.broken = _short(exc)
        return info
    try:
        if reader.is_encrypted:
            # 빈 암호(열기 암호 없음, 권한 암호만)는 열어 본다
            try:
                if not reader.decrypt(""):
                    info.encrypted = True
                    return info
            except Exception:
                info.encrypted = True
                return info
            info.encrypted = True  # 권한 암호만 있어도 합치면 보호가 풀리므로 빼고 진행
            return info
        info.pages = len(reader.pages)
        if info.pages == 0:
            info.broken = "쪽이 없습니다"
            return info
        try:
            info.bookmarks = _count_outline(reader.outline)
        except Exception:
            info.bookmarks = 0
        info.signed = _has_signature(reader)
    except Exception as exc:
        info.broken = _short(exc)
    return info


def _short(exc: Exception) -> str:
    s = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
    return s[:120]


# ---------------------------------------------------------------- 북마크 옮기기

def _copy_outline(reader: PdfReader, writer: PdfWriter, outline, page_map: dict[int, int],
                  parent) -> int:
    """원본 북마크 중 옮겨진 쪽을 가리키는 것만 parent 아래로 옮긴다. 옮긴 수를 돌려준다.

    가리키는 쪽이 빠졌으면 그 북마크는 버리고, 그 아래 북마크는 한 칸 위(parent)로 붙인다.
    """
    added = 0
    last = None
    for item in outline:
        if isinstance(item, list):
            target = last if last is not None else parent
            added += _copy_outline(reader, writer, item, page_map, target)
            continue
        last = None
        if not isinstance(item, Destination):
            continue
        try:
            src = reader.get_destination_page_number(item)
        except Exception:
            src = None
        if src is None or src not in page_map:
            continue
        title = str(item.title or "").strip() or "(제목 없음)"
        last = writer.add_outline_item(title, page_map[src], parent=parent)
        added += 1
    return added


# ---------------------------------------------------------------- 저장 공통

@dataclass
class SaveResult:
    path: str
    pages: int
    bookmarks: int
    skipped: list[str] = field(default_factory=list)  # 빼고 진행한 파일과 까닭
    mismatch: str = ""                                  # 저장 뒤 대조가 어긋나면 그 설명(할 일)


def _norm(p: str | os.PathLike) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(p)))


def unique_path(path: str | os.PathLike) -> str:
    """같은 이름이 있으면 ' (2)', ' (3)' … 을 붙인다."""
    p = Path(path)
    if not p.exists():
        return str(p)
    for n in range(2, 10000):
        cand = p.with_name(f"{p.stem} ({n}){p.suffix}")
        if not cand.exists():
            return str(cand)
    raise PdfToolError("같은 이름의 파일이 너무 많습니다")


def _guard_output(out_path: str, sources: list[str]) -> None:
    if not str(out_path).lower().endswith(".pdf"):
        raise PdfToolError("저장할 파일 이름은 .pdf 로 끝나야 합니다")
    o = _norm(out_path)
    for s in sources:
        if _norm(s) == o:
            raise PdfToolError("원본과 같은 파일에는 저장할 수 없습니다. 다른 이름을 골라 주세요.")
    parent = Path(out_path).parent
    if not parent.is_dir():
        raise PdfToolError(f"저장할 폴더가 없습니다: {parent}")


def _write_atomic(writer: PdfWriter, out_path: str, expect_pages: int,
                  expect_marks: int) -> tuple[str, str]:
    """임시 파일에 쓰고 다시 열어 대조한 뒤 새 이름으로 옮긴다. 있던 파일은 덮지 않는다."""
    final = unique_path(out_path)
    folder = str(Path(final).parent)
    fd, tmp = tempfile.mkstemp(prefix=".pdf도구_", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "wb") as fh:
            writer.write(fh)
        try:
            check = _open(tmp)
            got_pages = len(check.pages)
            got_marks = _count_outline(check.outline)
            del check
        except Exception as exc:
            raise PdfToolError(f"저장한 파일을 다시 열 수 없습니다: {_short(exc)}") from exc
        final = unique_path(final)  # 쓰는 사이 같은 이름이 생겼을 때
        os.rename(tmp, final)       # rename 은 있는 파일을 덮지 않는다
        tmp = ""
        mismatch = ""
        if got_pages != expect_pages or got_marks != expect_marks:
            # 결과 파일은 지우지 않고 '할 일'로 알린다
            mismatch = (f"저장 뒤 대조가 맞지 않습니다 — 쪽 {got_pages:,}/{expect_pages:,}, "
                        f"북마크 {got_marks:,}/{expect_marks:,}. 결과 파일을 열어 확인해 주세요.")
        return final, mismatch
    finally:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


# ---------------------------------------------------------------- 합치기

@dataclass
class MergeItem:
    path: str
    pages: str = "전체"        # '전체' 또는 '1-3, 7'
    title: str = ""            # 북마크 이름(비면 파일 이름)


def default_merge_name(folder: str | os.PathLike, now: _dt.datetime | None = None) -> str:
    now = now or _dt.datetime.now()
    return str(Path(folder) / f"합친문서_{now:%Y%m%d_%H%M}.pdf")


def merge_pdfs(items: list[MergeItem], out_path: str, *, auto_bookmarks: bool = True,
               keep_original_bookmarks: bool = True, skip_unusable: bool = True,
               progress=None) -> SaveResult:
    if not items:
        raise PdfToolError("합칠 파일이 없습니다")
    _guard_output(out_path, [it.path for it in items])
    writer = PdfWriter()
    skipped: list[str] = []
    total_pages = 0
    total_marks = 0
    for n, it in enumerate(items, 1):
        if progress:
            progress(n, len(items), it.path)
        info = inspect_pdf(it.path)
        if not info.usable:
            why = "암호 걸림" if info.encrypted else f"망가짐({info.broken})"
            if not skip_unusable:
                raise PdfToolError(f"{Path(it.path).name}: {why}")
            skipped.append(f"{Path(it.path).name} — {why}")
            continue
        reader = _open(it.path)
        order = parse_pages(it.pages, len(reader.pages))
        page_map: dict[int, int] = {}
        start = total_pages
        for src in order:
            writer.add_page(reader.pages[src])
            page_map.setdefault(src, total_pages)
            total_pages += 1
        parent = None
        if auto_bookmarks:
            title = (it.title or "").strip() or Path(it.path).stem
            parent = writer.add_outline_item(title, start)
            total_marks += 1
        if keep_original_bookmarks:
            try:
                outline = reader.outline
            except Exception:
                outline = []
            total_marks += _copy_outline(reader, writer, outline, page_map, parent)
    if total_pages == 0:
        raise PdfToolError("합칠 수 있는 쪽이 없습니다 (" + "; ".join(skipped) + ")")
    writer.page_mode = "/UseOutlines" if total_marks else writer.page_mode
    final, mismatch = _write_atomic(writer, out_path, total_pages, total_marks)
    return SaveResult(final, total_pages, total_marks, skipped, mismatch)


# ---------------------------------------------------------------- 빼내기

def extract_name(src: str, pages: list[int], folder: str | None = None) -> str:
    p = Path(src)
    return str(Path(folder or p.parent) / f"{p.stem}_{format_pages(pages)}쪽.pdf")


def _extract_one(reader: PdfReader, src: str, pages: list[int], out_path: str,
                 keep_bookmarks: bool) -> SaveResult:
    writer = PdfWriter()
    page_map: dict[int, int] = {}
    for i, src_page in enumerate(pages):
        writer.add_page(reader.pages[src_page])
        page_map.setdefault(src_page, i)
    marks = 0
    if keep_bookmarks:
        try:
            outline = reader.outline
        except Exception:
            outline = []
        marks = _copy_outline(reader, writer, outline, page_map, None)
        if marks:
            writer.page_mode = "/UseOutlines"
    final, mismatch = _write_atomic(writer, out_path, len(pages), marks)
    return SaveResult(final, len(pages), marks, mismatch=mismatch)


def extract_pages(src: str, pages: list[int], *, mode: str = "one", out_path: str | None = None,
                  out_dir: str | None = None, keep_bookmarks: bool = True) -> list[SaveResult]:
    """mode: 'one' 한 파일로, 'each' 쪽마다 따로, 'ranges' 이어진 범위마다 따로."""
    info = inspect_pdf(src)
    if info.encrypted:
        raise PdfToolError("암호가 걸린 파일이라 빼낼 수 없습니다")
    if info.broken:
        raise PdfToolError(f"열 수 없는 파일입니다: {info.broken}")
    if not pages:
        raise PdfToolError("고른 쪽이 없습니다")
    for p in pages:
        if p < 0 or p >= info.pages:
            raise PdfToolError(f"{p + 1}쪽은 없습니다 (이 파일은 {info.pages:,}쪽)")
    reader = _open(src)
    if mode == "one":
        target = out_path or extract_name(src, pages, out_dir)
        _guard_output(target, [src])
        return [_extract_one(reader, src, pages, target, keep_bookmarks)]
    if mode == "each":
        groups = [[p] for p in pages]
    elif mode == "ranges":
        groups = split_ranges(pages)
    else:
        raise PdfToolError(f"알 수 없는 저장 방식: {mode}")
    results = []
    for g in groups:
        target = extract_name(src, g, out_dir)
        _guard_output(target, [src])
        results.append(_extract_one(reader, src, g, target, keep_bookmarks))
    return results
