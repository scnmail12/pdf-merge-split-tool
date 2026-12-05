"""AI PDF 도구 화면(미색 바탕, 골드 주 단추 하나, 코발트 링크 글자).

① 합치기: 파일·폴더 넣기/끌어 놓기 → 순서(≡ 끌기·▲▼·맨 위/맨 아래·이름순) → 넣을 쪽·북마크 이름 → 새 파일로 저장
② 빼내기: 파일 열기 → 쪽 그림 격자에서 고르기/범위 쓰기 → 한 파일로·쪽마다·범위마다 저장
원본은 읽기만 한다. 인터넷·AI 로 보내지 않는다. 쓴 파일 이름을 따로 기록하지 않는다.
"""
from __future__ import annotations

import logging
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import __version__, dnd
from .core import (FileInfo, MergeItem, PdfToolError, default_merge_name, extract_name,
                   extract_pages, format_pages, inspect_pdf, merge_pdfs, parse_pages)
from .thumbs import ThumbCache

try:
    from . import theme as _studio   # 화면 모양(색·글꼴·단추 모양)
except Exception:  # pragma: no cover
    _studio = None

logging.getLogger("pypdf").setLevel(logging.ERROR)

APP_NAME = "AI PDF 도구"
TODO_BG, TODO_TEXT, DONE_TEXT, LINK = "#FDE6D3", "#8A3B0F", "#475569", "#1D4ED8"
FALLBACK = {"bg": "#F4F1EA", "surface": "#FBF9F4", "text": "#24211C", "muted": "#5A544A",
            "border": "#DDD6C8", "select": "#DCE7F8", "accent": "#F2C94C", "link": LINK,
            "heading": "#EFEBE2", "input_border": "#A89F8F"}
THUMB_W = 132


def _colors(root) -> dict:
    s = getattr(root, "_pdf_theme", None)
    c = dict(FALLBACK)
    if s and isinstance(s.get("c"), dict):
        c.update(s["c"])
    return c


def _autowrap(e):
    """wraplength 를 준 글은 놓인 폭에 맞춰 다시 감는다(작은 화면에서 잘림 방지)."""
    w = e.widget
    try:
        if int(str(w.cget("wraplength")) or 0) > 0 and e.width > 40:
            want = e.width - 4
            if abs(int(str(w.cget("wraplength"))) - want) > 8:
                w.configure(wraplength=want)
    except (tk.TclError, ValueError):
        pass


def _short_path(p: str, keep: int = 48) -> str:
    """긴 경로는 가운데를 줄여 보인다(전체 경로는 저장 뒤 결과 줄에 그대로 나온다)."""
    p = str(p)
    if len(p) <= keep:
        return p
    parts = Path(p).parts
    tail = str(Path(*parts[-2:])) if len(parts) > 2 else p[-keep:]
    return f"{parts[0]}…\\{tail}"


def _desktop() -> Path:
    for p in (Path.home() / "Desktop", Path.home() / "바탕 화면", Path.home()):
        if p.is_dir():
            return p
    return Path.cwd()


def _px(root, n: int) -> int:
    try:
        f = float(root.winfo_fpixels("1i")) / 96.0
    except tk.TclError:
        f = 1.0
    return int(round(n * (f if f > 0 else 1.0)))


# ====================================================================== 공통 조각

class ChipBar(ttk.Frame):
    """칩: 거르기만(첫 칩 강조). 고른 칩은 하늘색."""

    def __init__(self, master, on_pick, style_bg="YB.Card.TFrame"):
        super().__init__(master, style=style_bg)
        self.on_pick = on_pick
        self.buttons: dict[str, ttk.Button] = {}
        self.current = None

    def set_chips(self, chips: list[tuple[str, str]], current: str | None = None):
        for b in self.buttons.values():
            b.destroy()
        self.buttons.clear()
        keys = [k for k, _ in chips]
        self.current = current if current in keys else (keys[0] if keys else None)
        for key, label in chips:
            b = ttk.Button(self, text=label, command=lambda k=key: self.pick(k),
                           style="YB.ChipOn.TButton" if key == self.current else "YB.Chip.TButton")
            b.pack(side="left", padx=(0, 6))
            self.buttons[key] = b

    def pick(self, key):
        self.current = key
        for k, b in self.buttons.items():
            b.configure(style="YB.ChipOn.TButton" if k == key else "YB.Chip.TButton")
        self.on_pick(key)


class ScrollCanvas(ttk.Frame):
    """휠로 굴리는 그림판(쪽 그림 격자·미리보기)."""

    def __init__(self, master, bg):
        super().__init__(master, style="YB.Card.TFrame")
        self.canvas = tk.Canvas(self, background=bg, highlightthickness=0, borderwidth=0)
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.bar.grid(row=0, column=1, sticky="ns")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._wheel))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))

    def _wheel(self, e):
        self.canvas.yview_scroll(int(-e.delta / 120) * 3, "units")


# ====================================================================== ① 합치기

class MergeTab(ttk.Frame):
    COLS = ("grip", "no", "file", "pages", "title", "state")

    def __init__(self, app: "App", master):
        super().__init__(master, style="YB.Card.TFrame", padding=_px(app.root, 14))
        self.app = app
        self.root = app.root
        self.items: list[dict] = []   # path, info, pages, title
        self.filter = "all"
        self.drag_from = None
        self.out_var = tk.StringVar(value=default_merge_name(_desktop()))
        self.out_touched = False
        self.keep_marks = tk.BooleanVar(value=True)
        self.result_var = tk.StringVar(value="")
        self._editor = None
        self._preview_imgs: list = []
        self._build()

    # ---------------------------------------------------------------- 그리기
    def _build(self):
        c = _colors(self.root)
        self.columnconfigure(0, weight=2, uniform="m")
        self.columnconfigure(1, weight=1, uniform="m")
        self.rowconfigure(1, weight=1)

        left = ttk.Frame(self, style="YB.Card.TFrame")
        left.grid(row=0, column=0, rowspan=2, sticky="nsew", padx=(0, _px(self.root, 12)))
        left.columnconfigure(0, weight=1)
        left.rowconfigure(3, weight=1)
        self.head = ttk.Label(left, text="합칠 파일이 없습니다", style="YB.CardTitle.TLabel")
        self.head.grid(row=0, column=0, sticky="w")
        self.chips = ChipBar(left, self._pick_filter)
        self.chips.grid(row=1, column=0, sticky="w", pady=(6, 6))

        moves = ttk.Frame(left, style="YB.Card.TFrame")
        moves.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        self.move_buttons = []
        for text, fn in (("▲ 위로", lambda: self.move(-1)), ("▼ 아래로", lambda: self.move(1)),
                         ("맨 위", lambda: self.move("top")), ("맨 아래", lambda: self.move("bottom")),
                         ("빼기", self.remove_selected)):
            b = ttk.Button(moves, text=text, style="YB.Row.TButton", command=fn)
            b.pack(side="left", padx=(0, 4))
            self.move_buttons.append(b)
        self.move_hint = ttk.Label(moves, text="", style="YB.CardDesc.TLabel")
        self.move_hint.pack(side="left", padx=(8, 0))

        box = ttk.Frame(left, style="YB.Card.TFrame")
        box.grid(row=3, column=0, sticky="nsew")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(box, columns=self.COLS, show="headings", selectmode="browse")
        heads = {"grip": "", "no": "순서", "file": "파일", "pages": "넣을 쪽", "title": "북마크 이름",
                 "state": "상태"}
        widths = {"grip": 28, "no": 60, "file": 180, "pages": 80, "title": 130, "state": 270}
        for col in self.COLS:
            self.tree.heading(col, text=heads[col], anchor="w")
            self.tree.column(col, width=_px(self.root, widths[col]), minwidth=_px(self.root, 24),
                             stretch=col in ("file", "state"),
                             anchor="center" if col in ("grip", "no") else "w")
        ys = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ys.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        self.tree.tag_configure("todo", background=TODO_BG, foreground=TODO_TEXT)
        self.tree.tag_configure("done", foreground=c["text"])
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._show_preview())
        self.tree.bind("<Double-1>", self._begin_edit)
        self.tree.bind("<ButtonPress-1>", self._drag_start, add="+")
        self.tree.bind("<B1-Motion>", self._drag_move, add="+")
        self.tree.bind("<ButtonRelease-1>", self._drag_end, add="+")
        self.tree.bind("<Button-3>", self._menu)
        self.tree.bind("<Delete>", lambda e: self.remove_selected())
        self.empty = ttk.Label(box, style="YB.CardDesc.TLabel", justify="center",
                               text="위 [파일·폴더 넣기]를 누르거나\nPDF 파일·폴더를 이 창에 끌어 놓으세요.")
        self.empty.place(relx=0.5, rely=0.45, anchor="center")

        tips = ("≡ 줄을 잡고 끌어 옮기거나 ▲▼ 로 한 칸씩 옮깁니다. 맨 위·맨 아래·빼기는 줄을 오른쪽 단추로 눌러도 됩니다. "
                "'넣을 쪽'·'북마크 이름'은 두 번 눌러 고칩니다(쪽 예: 1-3, 7).")
        ttk.Label(left, text=tips, style="YB.CardDesc.TLabel", wraplength=_px(self.root, 300),
                  justify="left").grid(row=4, column=0, sticky="ew", pady=(6, 0))

        # 미리보기
        right = ttk.Frame(self, style="YB.Card.TFrame")
        right.grid(row=0, column=1, rowspan=2, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        self.prev_title = ttk.Label(right, text="미리보기", style="YB.CardTitle.TLabel")
        self.prev_title.grid(row=0, column=0, sticky="w")
        self.prev = ScrollCanvas(right, c["surface"])
        self.prev.grid(row=1, column=0, sticky="nsew", pady=(6, 0))
        self.prev.canvas.bind("<Configure>", lambda e: self._layout_preview())

        # 아래 줄: 저장할 곳 + 골드 단추 하나
        foot = ttk.Frame(self, style="YB.Card.TFrame")
        foot.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(_px(self.root, 10), 0))
        foot.columnconfigure(1, weight=1)
        ttk.Label(foot, text="저장할 곳", style="YB.Card.TLabel").grid(row=0, column=0, sticky="w")
        ent = ttk.Entry(foot, textvariable=self.out_var)
        ent.grid(row=0, column=1, sticky="ew", padx=6)
        ent.bind("<Key>", lambda e: setattr(self, "out_touched", True))
        ttk.Button(foot, text="바꾸기", style="YB.Row.TButton", command=self.pick_out).grid(row=0, column=2)
        ttk.Checkbutton(foot, text="원본 북마크를 파일 북마크 아래로 옮기기", variable=self.keep_marks,
                        style="YB.Card.TCheckbutton").grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.save_btn = ttk.Button(foot, text="합쳐서 새 파일로 저장", style="Accent.TButton",
                                   command=self.save)
        self.save_btn.grid(row=0, column=3, rowspan=2, sticky="e", padx=(_px(self.root, 16), 0))
        self.result = ttk.Label(self, textvariable=self.result_var, style="YB.CardDesc.TLabel",
                                wraplength=_px(self.root, 300), justify="left")
        self.result.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.refresh()

    # ---------------------------------------------------------------- 자료
    def add_paths(self, paths: list[str]):
        found: list[str] = []
        for p in paths:
            pp = Path(p)
            if pp.is_dir():
                found.extend(str(x) for x in sorted(pp.iterdir(), key=lambda x: x.name)
                             if x.is_file() and x.suffix.lower() == ".pdf")
            elif pp.is_file() and pp.suffix.lower() == ".pdf":
                found.append(str(pp))
        if not found:
            self.app.status("PDF 파일이 없습니다.")
            return
        self.app.busy(True, f"파일 {len(found):,}개 살피는 중…")

        def work():
            infos = [inspect_pdf(p) for p in found]
            self.app.call(lambda: self._added(infos))
        threading.Thread(target=work, daemon=True).start()

    def _added(self, infos: list[FileInfo]):
        self.app.busy(False)
        for info in infos:
            self.items.append({"path": info.path, "info": info,
                               "pages": f"전체({info.pages:,})" if info.usable else "—",
                               "title": Path(info.path).stem})
        if not self.out_touched and self.items:
            self.out_var.set(default_merge_name(Path(self.out_var.get()).parent))
        self.result_var.set("")
        first_new = len(self.items) - len(infos)
        self.refresh(select=first_new + 1 if len(infos) > 1 else first_new)
        locked = [i for i in infos if i.encrypted]
        broken = [i for i in infos if i.broken]
        if locked or broken:
            msg = []
            if locked:
                msg.append(f"암호가 걸린 파일 {len(locked):,}개")
            if broken:
                msg.append(f"열 수 없는(망가진) 파일 {len(broken):,}개")
            self.app.status(" · ".join(msg) + "는 표에 표시했고, 합칠 때 빼고 진행할지 묻습니다.")
        else:
            self.app.status(f"{len(infos):,}개 넣었습니다.")

    def total_pages(self) -> int:
        n = 0
        for it in self.items:
            if it["info"].usable:
                try:
                    n += len(parse_pages(it["pages"], it["info"].pages))
                except PdfToolError:
                    pass
        return n

    @staticmethod
    def page_error(it) -> str:
        if not it["info"].usable:
            return ""
        try:
            parse_pages(it["pages"], it["info"].pages)
            return ""
        except PdfToolError as exc:
            return str(exc)

    @staticmethod
    def needs_check(it) -> bool:
        info = it["info"]
        return (not info.usable) or info.signed or bool(it.get("bad"))

    def visible(self) -> list[int]:
        out = []
        for i, it in enumerate(self.items):
            info = it["info"]
            if self.filter == "check" and not self.needs_check(it):
                continue
            if self.filter == "marks" and not info.bookmarks:
                continue
            out.append(i)
        return out

    def refresh(self, select: int | None = None):
        if select is None:
            select = self.selected_index()
        self.tree.delete(*self.tree.get_children())
        for it in self.items:
            it["bad"] = self.page_error(it)
        for i in self.visible():
            it = self.items[i]
            info = it["info"]
            todo = self.needs_check(it)
            state = f"넣을 쪽 확인 — {it['bad']}" if it["bad"] else info.status
            self.tree.insert("", "end", iid=str(i), tags=("todo" if todo else "done",),
                             values=("≡", f"{i + 1:,}", Path(it["path"]).name, it["pages"], it["title"],
                                     state))
        n = len(self.items)
        check = sum(1 for it in self.items if self.needs_check(it))
        bad = sum(1 for it in self.items if it["bad"])
        if hasattr(self, "save_btn"):
            self.save_btn.state(["disabled"] if bad else ["!disabled"])
        marks = sum(1 for it in self.items if it["info"].bookmarks)
        self.head.configure(text=f"합칠 파일 {n:,}개 · 모두 {self.total_pages():,}쪽" if n
                            else "합칠 파일이 없습니다")
        self.chips.set_chips([("all", f"전체 {n:,}"), ("check", f"확인 필요 {check:,}"),
                              ("marks", f"북마크 있음 {marks:,}")], self.filter)
        filtered = self.filter != "all"
        for b in self.move_buttons[:4]:
            b.state(["disabled"] if filtered else ["!disabled"])
        self.move_hint.configure(text="거른 상태에서는 순서를 옮길 수 없습니다 — [전체]를 누르세요" if filtered else "")
        if n:
            self.empty.place_forget()
        else:
            self.empty.place(relx=0.5, rely=0.45, anchor="center")
        if select is not None and str(select) in self.tree.get_children():
            self.tree.selection_set(str(select))
            self.tree.see(str(select))
        self.app.update_summary()

    def selected_index(self) -> int | None:
        sel = self.tree.selection() if hasattr(self, "tree") else ()
        return int(sel[0]) if sel else None

    def _pick_filter(self, key):
        self.filter = key
        self.refresh()

    # ---------------------------------------------------------------- 순서
    def move(self, how):
        i = self.selected_index()
        if i is None or self.filter != "all":
            return
        it = self.items.pop(i)
        if how == "top":
            j = 0
        elif how == "bottom":
            j = len(self.items)
        else:
            j = max(0, min(len(self.items), i + how))
        self.items.insert(j, it)
        self.refresh(select=j)

    def sort_by_name(self):
        if not self.items:
            return
        cur = self.selected_index()
        keep = self.items[cur] if cur is not None else None
        self.items.sort(key=lambda it: Path(it["path"]).name)
        self.filter = "all"
        self.refresh(select=self.items.index(keep) if keep else 0)
        self.app.status("파일 이름순으로 정렬했습니다.")

    def remove_selected(self):
        i = self.selected_index()
        if i is None:
            return
        self.items.pop(i)
        self.refresh(select=min(i, len(self.items) - 1) if self.items else None)
        if not self.items:
            self._show_preview()

    def clear(self):
        self.items.clear()
        self.refresh()
        self._show_preview()

    def _drag_start(self, e):
        self._end_edit(commit=True)
        row = self.tree.identify_row(e.y)
        region = self.tree.identify_region(e.x, e.y)
        self.drag_from = int(row) if row and region == "cell" and self.filter == "all" else None

    def _drag_move(self, e):
        if self.drag_from is None:
            return
        row = self.tree.identify_row(e.y)
        if not row:
            return
        j = int(row)
        if j != self.drag_from:
            it = self.items.pop(self.drag_from)
            self.items.insert(j, it)
            self.drag_from = j
            self.refresh(select=j)

    def _drag_end(self, _e):
        self.drag_from = None

    def _menu(self, e):
        row = self.tree.identify_row(e.y)
        if not row:
            return
        self.tree.selection_set(row)
        m = tk.Menu(self, tearoff=0)
        state = "normal" if self.filter == "all" else "disabled"
        m.add_command(label="맨 위로", command=lambda: self.move("top"), state=state)
        m.add_command(label="맨 아래로", command=lambda: self.move("bottom"), state=state)
        m.add_separator()
        m.add_command(label="목록에서 빼기(원본은 그대로)", command=self.remove_selected)
        m.tk_popup(e.x_root, e.y_root)

    # ---------------------------------------------------------------- 칸 고치기
    def _begin_edit(self, e):
        row = self.tree.identify_row(e.y)
        col = self.tree.identify_column(e.x)
        if not row or col not in ("#4", "#5"):
            return
        i = int(row)
        it = self.items[i]
        if col == "#4" and not it["info"].usable:
            return
        x, y, w, h = self.tree.bbox(row, col)
        key = "pages" if col == "#4" else "title"
        var = tk.StringVar(value=it[key])
        ent = ttk.Entry(self.tree, textvariable=var)
        ent.place(x=x, y=y, width=w, height=h)
        ent.focus_set()
        ent.select_range(0, "end")
        self._editor = (ent, var, i, key)
        ent.bind("<Return>", lambda _e: self._end_edit(True))
        ent.bind("<Escape>", lambda _e: self._end_edit(False))
        ent.bind("<FocusOut>", lambda _e: self._end_edit(True))
        return "break"

    def _end_edit(self, commit: bool):
        if not self._editor:
            return
        ent, var, i, key = self._editor
        self._editor = None
        val = var.get().strip()
        ent.destroy()
        if not commit or i >= len(self.items):
            return
        it = self.items[i]
        if key == "pages":
            try:
                pages = parse_pages(val, it["info"].pages)
            except PdfToolError as exc:
                it["pages"] = val          # 틀린 값은 그대로 두고 할 일 배지 + 저장 잠금
                self.app.status(f"{Path(it['path']).name}: {exc}", warn=True)
                self.refresh(select=i)
                return
            all_pages = pages == list(range(it["info"].pages))
            it["pages"] = f"전체({it['info'].pages:,})" if all_pages else format_pages(pages) \
                if pages == sorted(pages) else val
        else:
            it["title"] = val or Path(it["path"]).stem
        self.refresh(select=i)

    # ---------------------------------------------------------------- 미리보기
    def _show_preview(self):
        i = self.selected_index()
        cv = self.prev.canvas
        cv.delete("all")
        self._preview_imgs.clear()
        self._preview_pages = []
        if i is None or i >= len(self.items):
            self.prev_title.configure(text="미리보기")
            return
        it = self.items[i]
        info = it["info"]
        self.prev_title.configure(text=f"미리보기 — {i + 1:,}번 {Path(it['path']).name}")
        if not info.usable:
            cv.create_text(12, 12, anchor="nw", text=info.status, fill=TODO_TEXT,
                           font="YBBodyFont")
            return
        try:
            pages = parse_pages(it["pages"], info.pages)
        except PdfToolError:
            pages = list(range(info.pages))
        self._preview_path = it["path"]
        self._preview_pages = pages[:60]
        self._layout_preview()

    def _layout_preview(self):
        cv = self.prev.canvas
        cv.delete("all")
        self._preview_imgs.clear()
        pages = getattr(self, "_preview_pages", [])
        if not pages:
            return
        width = max(cv.winfo_width(), 200)
        tw = _px(self.root, 112)
        gap = _px(self.root, 10)
        cols = max(1, (width - gap) // (tw + gap))
        th = int(tw * 1.414)
        for k, p in enumerate(pages):
            r, col = divmod(k, cols)
            x = gap + col * (tw + gap)
            y = gap + r * (th + gap + 18)
            cv.create_rectangle(x, y, x + tw, y + th, outline="#B8C0CC", fill="#FFFFFF",
                                tags=(f"box{k}",))
            cv.create_text(x + tw - 4, y + th + 2, anchor="ne", text=f"{p + 1:,}", fill=DONE_TEXT,
                           font="YBSmallFont")
            self._thumb(cv, self._preview_path, p, x, y, tw, th)
        rows = (len(pages) + cols - 1) // cols
        cv.configure(scrollregion=(0, 0, width, gap + rows * (th + gap + 18)))
        if len(getattr(self, "_preview_pages", [])) >= 60:
            cv.create_text(gap, gap + rows * (th + gap + 18), anchor="nw", fill=DONE_TEXT,
                           text="앞 60쪽만 보입니다", font="YBSmallFont")

    def _thumb(self, cv, path, page, x, y, tw, th):
        def place(data):
            if not data or getattr(self, "_preview_path", None) != path:
                return
            try:
                img = tk.PhotoImage(data=data, format="PPM")
            except tk.TclError:
                return
            self._preview_imgs.append(img)
            cv.create_image(x + tw // 2, y + th // 2, image=img)
        data = self.app.thumbs.request(path, page, tw - 4,
                                       lambda key, d: self.app.call(lambda: place(d)))
        if data is not None:
            place(data)

    # ---------------------------------------------------------------- 저장
    def pick_out(self):
        cur = Path(self.out_var.get() or default_merge_name(_desktop()))
        p = filedialog.asksaveasfilename(title="합친 파일 저장할 곳", initialdir=str(cur.parent),
                                         initialfile=cur.name, defaultextension=".pdf",
                                         filetypes=[("PDF", "*.pdf")], confirmoverwrite=False)
        if p:
            self.out_var.set(p)
            self.out_touched = True

    def save(self):
        self._end_edit(True)
        if not self.items:
            self.app.status("합칠 파일을 먼저 넣으세요.", warn=True)
            return
        bad = [it for it in self.items if not it["info"].usable]
        if bad:
            names = "\n".join(f"· {Path(it['path']).name} — {it['info'].status}" for it in bad[:8])
            more = f"\n… 외 {len(bad) - 8:,}개" if len(bad) > 8 else ""
            if not messagebox.askyesno(APP_NAME, f"아래 파일은 열 수 없어 빼고 합칩니다. 진행할까요?\n\n{names}{more}",
                                       parent=self.root):
                return
        signed = [it for it in self.items if it["info"].usable and it["info"].signed]
        if signed:
            names = "\n".join(f"· {Path(it['path']).name}" for it in signed[:8])
            if not messagebox.askyesno(APP_NAME, "전자서명이 있는 파일이 있습니다. 합친 파일에서는 서명 효력이 없습니다. "
                                       f"그래도 합칠까요?\n\n{names}", parent=self.root):
                return
        items = [MergeItem(it["path"], it["pages"], it["title"]) for it in self.items]
        out = self.out_var.get().strip()
        keep = self.keep_marks.get()
        self.app.busy(True, "합치는 중…")
        self.save_btn.state(["disabled"])

        def work():
            try:
                res = merge_pdfs(items, out, keep_original_bookmarks=keep)
                self.app.call(lambda: self._saved(res, None))
            except PdfToolError as exc:
                self.app.call(lambda e=exc: self._saved(None, str(e)))
            except Exception as exc:  # 예상 못 한 오류도 원본은 그대로
                self.app.call(lambda e=exc: self._saved(None, f"저장하지 못했습니다: {e}"))
        threading.Thread(target=work, daemon=True).start()

    def _saved(self, res, err):
        self.app.busy(False)
        self.save_btn.state(["!disabled"])
        if err:
            self.app.status(err, warn=True)
            self.result_var.set(err)
            return
        skipped = f" · 뺀 파일 {len(res.skipped):,}개" if res.skipped else ""
        if res.mismatch:
            text = f"저장했습니다: {res.path}\n할 일 — {res.mismatch}{skipped}"
            self.app.status(res.mismatch, warn=True, link=res.path)
        else:
            text = (f"저장했습니다: {res.path}\n다시 열어 대조함 — {res.pages:,}쪽 · 북마크 {res.bookmarks:,}개 일치"
                    f"{skipped}. 원본 파일은 바꾸지 않았습니다.")
            self.app.status("합친 파일을 저장했습니다.", link=res.path)
        self.result_var.set(text)
        self.out_var.set(default_merge_name(Path(res.path).parent))
        self.out_touched = False


# ====================================================================== ② 빼내기

class ExtractTab(ttk.Frame):
    def __init__(self, app: "App", master):
        super().__init__(master, style="YB.Card.TFrame", padding=_px(app.root, 14))
        self.app = app
        self.root = app.root
        self.info: FileInfo | None = None
        self.selected: set[int] = set()
        self.show = "all"
        self.mode = tk.StringVar(value="one")
        self.range_var = tk.StringVar()
        self.keep_marks = tk.BooleanVar(value=True)
        self.out_dir = tk.StringVar(value="")
        self.result_var = tk.StringVar(value="")
        self._imgs: dict[int, tk.PhotoImage] = {}
        self._build()

    def _build(self):
        c = _colors(self.root)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)
        self.head = ttk.Label(self, text="빼낼 PDF 를 위 [파일 열기]로 고르거나 이 창에 끌어 놓으세요",
                              style="YB.CardTitle.TLabel")
        self.head.grid(row=0, column=0, sticky="w")
        bar = ttk.Frame(self, style="YB.Card.TFrame")
        bar.grid(row=1, column=0, sticky="ew", pady=(6, 6))
        self.chips = ChipBar(bar, self._pick_show)
        self.chips.pack(side="left")
        ttk.Label(bar, text="쪽 번호로 고르기", style="YB.CardDesc.TLabel").pack(side="left", padx=(12, 4))
        ent = ttk.Entry(bar, textvariable=self.range_var, width=16)
        ent.pack(side="left")
        ent.bind("<Return>", lambda e: self.apply_range())
        ttk.Button(bar, text="고르기", style="YB.Row.TButton", command=self.apply_range).pack(side="left", padx=4)
        ttk.Button(bar, text="모두 고르기", style="YB.Row.TButton", command=self.select_all).pack(side="left", padx=4)
        ttk.Button(bar, text="모두 풀기", style="YB.Row.TButton", command=self.select_none).pack(side="left", padx=4)
        ttk.Label(self, text="쪽 그림을 누르면 고르고, 다시 누르면 풉니다. Shift 를 누른 채 누르면 앞에 누른 쪽부터 이어서 고릅니다.",
                  style="YB.CardDesc.TLabel").grid(row=2, column=0, sticky="w")
        self.grid_view = ScrollCanvas(self, c["surface"])
        self.grid_view.grid(row=3, column=0, sticky="nsew", pady=(6, 0))
        cv = self.grid_view.canvas
        cv.bind("<Configure>", lambda e: self.layout())
        cv.bind("<Button-1>", self._click)
        self._last_click = None

        foot = ttk.Frame(self, style="YB.Card.TFrame")
        foot.grid(row=4, column=0, sticky="ew", pady=(_px(self.root, 10), 0))
        foot.columnconfigure(5, weight=1)
        ttk.Label(foot, text="저장 방식", style="YB.Card.TLabel").grid(row=0, column=0, sticky="w")
        for k, (val, text) in enumerate((("one", "한 파일로"), ("each", "쪽마다 따로"), ("ranges", "범위마다 따로"))):
            ttk.Radiobutton(foot, text=text, value=val, variable=self.mode, style="YB.Card.TRadiobutton"
                            ).grid(row=0, column=1 + k, padx=(8, 0), sticky="w")
        ttk.Checkbutton(foot, text="고른 쪽을 가리키는 원본 북마크만 남기기", variable=self.keep_marks,
                        style="YB.Card.TCheckbutton").grid(row=1, column=0, columnspan=5, sticky="w", pady=(4, 0))
        where = ttk.Frame(foot, style="YB.Card.TFrame")
        where.grid(row=2, column=0, columnspan=6, sticky="w", pady=(4, 0))
        self.dir_label = ttk.Label(where, text="", style="YB.CardDesc.TLabel")
        self.dir_label.pack(side="left")
        ttk.Button(where, text="저장 폴더 바꾸기", style="YB.Row.TButton", command=self.pick_dir
                   ).pack(side="left", padx=(8, 0))
        self.save_btn = ttk.Button(foot, text="고른 쪽 새 파일로 저장", style="Accent.TButton", command=self.save)
        self.save_btn.grid(row=0, column=6, rowspan=3, sticky="e", padx=(_px(self.root, 16), 0))
        ttk.Label(self, textvariable=self.result_var, style="YB.CardDesc.TLabel", justify="left",
                  wraplength=_px(self.root, 300)).grid(row=5, column=0, sticky="ew", pady=(6, 0))
        self.update_head()

    # ---------------------------------------------------------------- 파일
    def open_file(self, path: str | None = None):
        if path is None:
            path = filedialog.askopenfilename(title="빼낼 PDF 열기", filetypes=[("PDF", "*.pdf")])
            if not path:
                return
        info = inspect_pdf(path)
        if info.encrypted:
            messagebox.showinfo(APP_NAME, "암호가 걸린 파일이라 빼낼 수 없습니다.\n(이 도구는 암호를 풀지 않습니다)",
                                parent=self.root)
            return
        if info.broken:
            messagebox.showinfo(APP_NAME, f"열 수 없는 파일입니다.\n{info.broken}", parent=self.root)
            return
        self.app.thumbs.cancel()
        self.info = info
        self.selected.clear()
        self._imgs.clear()
        self.show = "all"
        self.result_var.set("")
        if not self.out_dir.get():
            self.out_dir.set(str(Path(path).parent))
        self.grid_view.canvas.yview_moveto(0)
        self.update_head()
        self.layout()
        note = " · 전자서명이 있는 파일 — 빼낸 파일에서는 서명 효력이 없습니다" if info.signed else ""
        self.app.status(f"{Path(path).name} 열었습니다 ({info.pages:,}쪽){note}.", warn=bool(note))

    def pick_dir(self):
        d = filedialog.askdirectory(title="빼낸 파일 저장할 폴더", initialdir=self.out_dir.get() or str(_desktop()))
        if d:
            self.out_dir.set(d)
            self.update_head()

    # ---------------------------------------------------------------- 고르기
    def pages_shown(self) -> list[int]:
        if not self.info:
            return []
        if self.show == "sel":
            return sorted(self.selected)
        return list(range(self.info.pages))

    def update_head(self):
        if not self.info:
            self.chips.set_chips([("all", "전체 쪽"), ("sel", "고른 쪽만")], self.show)
            self.dir_label.configure(text="")
            self.app.update_summary()
            return
        n = len(self.selected)
        self.head.configure(text=f"{Path(self.info.path).name} · {self.info.pages:,}쪽 중 {n:,}쪽 고름")
        self.chips.set_chips([("all", f"전체 쪽 {self.info.pages:,}"), ("sel", f"고른 쪽만 {n:,}")], self.show)
        self.dir_label.configure(text=f"저장할 폴더: {_short_path(self.out_dir.get())}  ·  이름 예: "
                                 f"{Path(extract_name(self.info.path, sorted(self.selected) or [0])).name}")
        self.app.update_summary()

    def _pick_show(self, key):
        self.show = key
        self.grid_view.canvas.yview_moveto(0)
        self.layout()

    def apply_range(self):
        if not self.info:
            return
        try:
            pages = parse_pages(self.range_var.get(), self.info.pages)
        except PdfToolError as exc:
            self.app.status(str(exc), warn=True)
            return
        self.selected = set(pages)
        self.update_head()
        self.layout()

    def select_all(self):
        if self.info:
            self.selected = set(range(self.info.pages))
            self.update_head()
            self.layout()

    def select_none(self):
        self.selected.clear()
        self.update_head()
        self.layout()

    # ---------------------------------------------------------------- 쪽 그림 격자
    def _geom(self):
        cv = self.grid_view.canvas
        width = max(cv.winfo_width(), 300)
        tw = _px(self.root, 120)
        gap = _px(self.root, 12)
        cols = max(1, (width - gap) // (tw + gap))
        th = int(tw * 1.414)
        return width, tw, th, gap, cols

    def layout(self):
        cv = self.grid_view.canvas
        cv.delete("all")
        pages = self.pages_shown()
        self._cells = []
        if not pages:
            return
        width, tw, th, gap, cols = self._geom()
        rows = (len(pages) + cols - 1) // cols
        total_h = gap + rows * (th + gap + 20)
        cv.configure(scrollregion=(0, 0, width, total_h))
        for k, p in enumerate(pages):
            r, col = divmod(k, cols)
            x = gap + col * (tw + gap)
            y = gap + r * (th + gap + 20)
            self._cells.append((p, x, y, tw, th))
        self._draw_visible()
        cv.bind("<Configure>", lambda e: self.layout())
        self.grid_view.bar.configure(command=self._yview)
        cv.configure(yscrollcommand=self._yscroll)

    def _yview(self, *args):
        self.grid_view.canvas.yview(*args)
        self._draw_visible()

    def _yscroll(self, a, b):
        self.grid_view.bar.set(a, b)
        self.after_idle(self._draw_visible)

    def _draw_visible(self):
        cv = self.grid_view.canvas
        if not self.info or not getattr(self, "_cells", None):
            return
        top = cv.canvasy(0)
        bottom = top + cv.winfo_height()
        for p, x, y, tw, th in self._cells:
            if y + th < top - th or y > bottom + th:
                continue
            tag = f"p{p}"
            if cv.find_withtag(tag):
                continue
            on = p in self.selected
            cv.create_rectangle(x, y, x + tw, y + th, fill="#FFFFFF", outline="", tags=(tag,))
            cv.create_rectangle(x, y, x + tw, y + th, fill="", outline=LINK if on else "#B8C0CC",
                                width=3 if on else 1, tags=(tag, f"frame{p}"))
            cv.create_text(x + tw - 4, y + th + 3, anchor="ne", text=f"{p + 1:,}", fill=DONE_TEXT,
                           font="YBSmallFont", tags=(tag,))
            self._place_img(p, x, y, tw, th)
            if on:
                cv.create_text(x + tw - 6, y + 4, anchor="ne", text="☑", fill=LINK, font="YBBoldFont",
                               tags=(tag, f"ck{p}"))

    def _place_img(self, p, x, y, tw, th):
        cv = self.grid_view.canvas
        path = self.info.path

        def put(data):
            if not data or not self.info or self.info.path != path:
                return
            if p not in self._imgs:
                try:
                    self._imgs[p] = tk.PhotoImage(data=data, format="PPM")
                except tk.TclError:
                    return
            if cv.find_withtag(f"p{p}") and not cv.find_withtag(f"img{p}"):
                cell = next(((x2, y2, tw2, th2) for q, x2, y2, tw2, th2 in self._cells if q == p), None)
                if cell:
                    x2, y2, tw2, th2 = cell
                    cv.create_image(x2 + tw2 // 2, y2 + th2 // 2, image=self._imgs[p], tags=(f"p{p}", f"img{p}"))
                    cv.tag_raise(f"frame{p}")
                    cv.tag_raise(f"ck{p}")
        if p in self._imgs:
            put(b"x")
            return
        data = self.app.thumbs.request(path, p, tw - 6, lambda key, d: self.app.call(lambda: put(d)))
        if data is not None:
            put(data)

    def _click(self, e):
        if not self.info:
            return
        cv = self.grid_view.canvas
        x, y = cv.canvasx(e.x), cv.canvasy(e.y)
        for p, cx, cy, tw, th in getattr(self, "_cells", []):
            if cx <= x <= cx + tw and cy <= y <= cy + th + 18:
                if e.state & 0x0001 and self._last_click is not None:   # Shift
                    a, b = sorted((self._last_click, p))
                    self.selected.update(range(a, b + 1))
                elif p in self.selected:
                    self.selected.discard(p)
                else:
                    self.selected.add(p)
                self._last_click = p
                self.update_head()
                if self.show == "sel":
                    self.layout()
                else:
                    cv.delete(f"p{p}")
                    self._draw_visible()
                return

    # ---------------------------------------------------------------- 저장
    def save(self):
        if not self.info:
            self.app.status("빼낼 PDF 를 먼저 여세요.", warn=True)
            return
        if not self.selected:
            self.app.status("빼낼 쪽을 고르세요.", warn=True)
            return
        if self.info.signed and not messagebox.askyesno(
                APP_NAME, "전자서명이 있는 파일입니다. 빼낸 파일에서는 서명 효력이 없습니다. 그래도 저장할까요?",
                parent=self.root):
            return
        pages = sorted(self.selected)
        mode = self.mode.get()
        folder = self.out_dir.get() or str(Path(self.info.path).parent)
        if mode == "each" and len(pages) > 50 and not messagebox.askyesno(
                APP_NAME, f"파일 {len(pages):,}개가 만들어집니다. 진행할까요?", parent=self.root):
            return
        self.app.busy(True, "빼내는 중…")
        self.save_btn.state(["disabled"])
        src = self.info.path
        keep = self.keep_marks.get()

        def work():
            try:
                res = extract_pages(src, pages, mode=mode, out_dir=folder, keep_bookmarks=keep)
                self.app.call(lambda: self._saved(res, None))
            except PdfToolError as exc:
                self.app.call(lambda e=exc: self._saved(None, str(e)))
            except Exception as exc:
                self.app.call(lambda e=exc: self._saved(None, f"저장하지 못했습니다: {e}"))
        threading.Thread(target=work, daemon=True).start()

    def _saved(self, res, err):
        self.app.busy(False)
        self.save_btn.state(["!disabled"])
        if err:
            self.app.status(err, warn=True)
            self.result_var.set(err)
            return
        pages = sum(r.pages for r in res)
        marks = sum(r.bookmarks for r in res)
        first = res[0].path
        more = f" 외 {len(res) - 1:,}개" if len(res) > 1 else ""
        bad = [r for r in res if r.mismatch]
        if bad:
            self.result_var.set(f"저장했습니다: {first}{more}\n할 일 — {bad[0].mismatch}")
            self.app.status(bad[0].mismatch, warn=True, link=first)
            return
        self.result_var.set(f"저장했습니다: {first}{more}\n다시 열어 대조함 — 파일 {len(res):,}개 · 모두 {pages:,}쪽 · "
                            f"북마크 {marks:,}개 일치. 원본 파일은 바꾸지 않았습니다.")
        self.app.status("고른 쪽을 새 파일로 저장했습니다.", link=first)


# ====================================================================== 창

class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.q: queue.Queue = queue.Queue()
        self.thumbs = ThumbCache()
        root.title(f"{APP_NAME} {__version__}")
        if _studio is not None:
            try:
                _studio.theme(root)
            except Exception:
                pass
        c = _colors(root)
        root.configure(background=c["bg"])
        st = ttk.Style(root)
        if _studio is None:
            st.theme_use("clam")
        for name in ("YB.Card.TRadiobutton", "YB.Card.TCheckbutton"):
            st.configure(name, background=c["surface"], foreground=c["text"], font="YBBodyFont")
            st.map(name, background=[("active", c["surface"])])
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w, h = min(_px(root, 1320), sw - 40), min(_px(root, 860), sh - 80)
        root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
        root.minsize(min(1100, sw - 20), min(620, sh - 60))
        self.link_path = None
        self._build()
        self.root.after(80, self._poll)
        dnd.enable(root, self.dropped)
        root.bind_class("TLabel", "<Configure>", _autowrap, add="+")

    def _build(self):
        root = self.root
        c = _colors(root)
        # 아래 상태줄을 먼저 붙여야 작은 화면(1366×768)에서도 잘리지 않는다
        foot = tk.Frame(root, background=c.get("footer", c["heading"]))
        foot.pack(fill="x", side="bottom")
        self.status_var = tk.StringVar(value="원본 PDF 는 읽기만 하고, 결과는 늘 새 파일로 저장합니다. 인터넷·AI 로 보내지 않습니다.")
        self.status_lbl = tk.Label(foot, textvariable=self.status_var, anchor="w", font="YBSmallFont",
                                   background=c.get("footer", c["heading"]), foreground=c["text"],
                                   padx=_px(root, 12), pady=_px(root, 6))
        self.status_lbl.pack(side="left", fill="x", expand=True)
        self.open_btn = ttk.Button(foot, text="저장한 폴더 열기 →", style="YB.LinkFoot.TButton", command=self.open_link)
        self.progress = ttk.Progressbar(foot, mode="indeterminate", length=_px(root, 140))
        outer = ttk.Frame(root, style="TFrame", padding=(_px(root, 18), _px(root, 12), _px(root, 18), _px(root, 10)))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)

        head = ttk.Frame(outer, style="TFrame")
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(0, weight=1)
        ttk.Label(head, text=APP_NAME, style="YB.ScreenTitle.TLabel").grid(row=0, column=0, sticky="w")
        self.summary = ttk.Label(head, text="", style="YB.ScreenDesc.TLabel")
        self.summary.grid(row=1, column=0, sticky="w")
        acts = ttk.Frame(head, style="TFrame")
        acts.grid(row=0, column=1, rowspan=2, sticky="e")
        self.btn_add = ttk.Button(acts, text="파일·폴더 넣기", command=self.add_files)
        self.btn_add.pack(side="left", padx=(0, 6))
        self.btn_sort = ttk.Button(acts, text="이름순 정렬", command=lambda: self.merge.sort_by_name())
        self.btn_sort.pack(side="left", padx=(0, 6))
        self.btn_more = ttk.Button(acts, text="상세 ▾", command=self._post_more)
        self.more = tk.Menu(self.btn_more, tearoff=0)
        self.more.add_command(label="폴더째 넣기…", command=self.add_folder)
        self.more.add_command(label="합칠 목록 모두 비우기(원본은 그대로)", command=lambda: self.merge.clear())
        self.more.add_separator()
        self.more.add_command(label="사용 안내", command=self.show_help)
        self.more.add_command(label="오픈소스 고지", command=self.show_notices)
        self.btn_more.pack(side="left")

        tabs = ttk.Frame(outer, style="TFrame")
        tabs.grid(row=1, column=0, sticky="w", pady=(_px(root, 10), 0))
        self.tab_buttons = {}
        for key, text in (("merge", "① 합치기"), ("extract", "② 빼내기")):
            b = ttk.Button(tabs, text=text, style="Studio.Tab.TButton", command=lambda k=key: self.show(k))
            b.pack(side="left", padx=(0, 2))
            self.tab_buttons[key] = b

        body = ttk.Frame(outer, style="YB.Card.TFrame")
        body.grid(row=2, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.merge = MergeTab(self, body)
        self.extract = ExtractTab(self, body)
        for f in (self.merge, self.extract):
            f.grid(row=0, column=0, sticky="nsew")
        self.current = "merge"
        self.show("merge")

    # ---------------------------------------------------------------- 공통
    def _post_more(self):
        b = self.btn_more
        self.more.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())

    def call(self, fn):
        self.q.put(fn)

    def _poll(self):
        try:
            while True:
                self.q.get_nowait()()
        except queue.Empty:
            pass
        self.root.after(60, self._poll)

    def busy(self, on: bool, text: str = ""):
        if on:
            self.status(text)
            self.progress.pack(side="right", padx=_px(self.root, 12))
            self.progress.start(12)
            self.root.configure(cursor="watch")
        else:
            self.progress.stop()
            self.progress.pack_forget()
            self.root.configure(cursor="")

    def status(self, text: str, warn: bool = False, link: str | None = None):
        c = _colors(self.root)
        self.status_var.set(text)
        self.status_lbl.configure(foreground=TODO_TEXT if warn else c["text"])
        self.link_path = link
        if link:
            self.open_btn.pack(side="right", padx=_px(self.root, 8))
        else:
            self.open_btn.pack_forget()

    def open_link(self):
        if self.link_path and os.path.exists(self.link_path):
            os.startfile(str(Path(self.link_path).parent))  # noqa: S606 - 탐색기로 폴더만 연다

    def show(self, key):
        self.current = key
        (self.merge if key == "merge" else self.extract).tkraise()
        for k, b in self.tab_buttons.items():
            b.configure(style="Studio.Active.TButton" if k == key else "Studio.Tab.TButton")
        merging = key == "merge"
        self.btn_add.configure(text="파일·폴더 넣기" if merging else "파일 열기")
        if merging:
            self.btn_sort.pack(side="left", padx=(0, 6), before=self.btn_more)
        else:
            self.btn_sort.pack_forget()
        self.update_summary()

    def update_summary(self):
        if not hasattr(self, "merge") or not hasattr(self, "extract"):
            return
        m = self.merge
        n = len(m.items)
        check = sum(1 for it in m.items if m.needs_check(it))
        if self.current == "merge":
            text = (f"합칠 파일 {n:,}개 · {m.total_pages():,}쪽" + (f" · 확인 필요 {check:,}개" if check else "")
                    if n else "PDF 여러 개를 정한 순서대로 하나로 합치고, 파일마다 북마크를 붙입니다.")
        else:
            e = self.extract
            text = (f"{Path(e.info.path).name} · {e.info.pages:,}쪽 중 {len(e.selected):,}쪽 고름" if e.info
                    else "PDF 에서 필요한 쪽만 골라 새 파일로 저장합니다.")
        self.summary.configure(text=text)

    def add_files(self):
        if self.current == "extract":
            self.extract.open_file()
            return
        paths = filedialog.askopenfilenames(title="합칠 PDF 넣기", filetypes=[("PDF", "*.pdf")])
        if paths:
            self.merge.add_paths(list(paths))

    def add_folder(self):
        d = filedialog.askdirectory(title="PDF 가 든 폴더 넣기(이름순)")
        if d:
            self.show("merge")
            self.merge.add_paths([d])

    def dropped(self, files: list[str]):
        if self.current == "extract":
            pdfs = [f for f in files if f.lower().endswith(".pdf") and os.path.isfile(f)]
            if pdfs:
                self.extract.open_file(pdfs[0])
            return
        self.merge.add_paths(files)

    def show_help(self):
        messagebox.showinfo(APP_NAME, (
            "① 합치기\n"
            " · [파일·폴더 넣기] 또는 끌어 놓기로 PDF 를 넣습니다(폴더는 이름순).\n"
            " · ≡ 끌기, ▲▼, 맨 위·맨 아래, [이름순 정렬]로 순서를 정합니다.\n"
            " · '넣을 쪽'에 전체 또는 1-3, 7 처럼 적습니다. '북마크 이름'도 두 번 눌러 고칩니다.\n"
            " · 파일마다 북마크가 생기고, 원본 북마크는 그 아래로 옮겨집니다.\n\n"
            "② 빼내기\n"
            " · 쪽 그림을 눌러 고르거나 쪽 번호를 적어 고릅니다.\n"
            " · 한 파일로 / 쪽마다 따로 / 범위마다 따로 저장합니다.\n\n"
            "원본은 바꾸지 않고 늘 새 파일로 저장합니다. 저장 뒤 다시 열어 쪽 수·북마크 수를 대조합니다.\n"
            "암호 풀기·글자 인식(OCR)·쪽 돌리기는 하지 않습니다. 인터넷·AI 로 보내지 않습니다."), parent=self.root)

    def show_notices(self):
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
        for cand in (base / "THIRD_PARTY_NOTICES.md", Path(__file__).resolve().parent.parent / "THIRD_PARTY_NOTICES.md"):
            if cand.is_file():
                os.startfile(str(cand))  # noqa: S606
                return
        messagebox.showinfo(APP_NAME, "pypdf 6.21.2 (BSD-3-Clause), pypdfium2 5.14.0 (Apache-2.0 / BSD-3-Clause), "
                            "PDFium (BSD-3-Clause)", parent=self.root)


def main(argv: list[str] | None = None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    # 보조 옵션(화면 확인용): --extract 파일 [--select 1-3,7] · --size 1366x728
    opts: dict[str, str] = {}
    rest: list[str] = []
    it = iter(argv)
    for a in it:
        if a in ("--extract", "--select", "--size"):
            opts[a] = next(it, "")
        else:
            rest.append(a)
    root = tk.Tk()
    app = App(root)
    if opts.get("--size"):
        try:
            w, h = (int(x) for x in opts["--size"].lower().split("x"))
            root.geometry(f"{w}x{h}+0+0")
        except ValueError:
            pass
    pdfs = [a for a in rest if a.lower().endswith(".pdf")]
    if pdfs:
        root.after(200, lambda: app.merge.add_paths(pdfs))
    if opts.get("--extract"):
        def open_extract():
            app.show("extract")
            app.extract.open_file(opts["--extract"])
            if opts.get("--select"):
                app.extract.range_var.set(opts["--select"])
                app.extract.apply_range()
        root.after(300, open_extract)
    root.mainloop()


if __name__ == "__main__":
    main()
