# SPDX-License-Identifier: MIT
"""화면 모양(색·글꼴·ttk 스타일)을 한곳에서 정한다.

app.py 가 쓰는 것만 정의한다.
- 이름 있는 글꼴: YBTitleFont · YBSectionFont · YBBodyFont · YBBoldFont · YBSmallFont
- ttk 스타일: YB.* · Accent.TButton · Studio.Tab/Active.TButton 과 기본 위젯
- root._pdf_theme['c']: 색 표(app.py 의 _colors 가 읽는다)

모양: 미색 바탕, 골드 주 단추(#F2C94C + 먹색 글씨) 하나, 코발트 링크 글자, 하늘색 선택 줄.
여러 번 불러도 결과가 같다. 파일을 쓰거나 네트워크에 닿지 않는다.
"""
from __future__ import annotations

import os
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont
from tkinter import ttk

__all__ = ["COLORS", "SIZES", "theme"]

# 글자 크기(pt). 가장 작은 글도 11pt 밑으로 내리지 않는다.
SIZES = {"body": 13, "small": 11, "title": 20, "section": 15}

# 미색 바탕 색 표. 글자와 바탕의 대비는 WCAG AA(4.5:1) 이상으로 맞췄다.
COLORS = {
    "bg": "#F4F1EA", "surface": "#FBF9F4", "text": "#24211C", "muted": "#5A544A",
    "border": "#DDD6C8", "input_border": "#A89F8F", "heading": "#EFEBE2", "footer": "#EFEBE2",
    "hover": "#EFEBE2",
    "accent": "#F2C94C", "accent_hover": "#E8BC35", "accent_pressed": "#D9AB22",
    "accent_disabled": "#EFE3B8", "on_accent": "#111827",
    "select": "#DCE7F8", "select_text": "#0F172A",
    "link": "#1D4ED8", "focus": "#1D4ED8",
}
SELECT_LINE = "#1D4ED8"   # 고른 칩 테두리

FONT_SPEC = {
    "YBTitleFont": ("title", "bold"),
    "YBSectionFont": ("section", "bold"),
    "YBBodyFont": ("body", "normal"),
    "YBBoldFont": ("body", "bold"),
    "YBSmallFont": ("small", "normal"),
}
# Tk 기본 글꼴도 본문 글꼴을 따르게 한다(메뉴·대화상자 등).
TK_NAMED = {
    "TkDefaultFont": "YBBodyFont", "TkTextFont": "YBBodyFont", "TkMenuFont": "YBBodyFont",
    "TkHeadingFont": "YBBoldFont", "TkCaptionFont": "YBSectionFont",
    "TkSmallCaptionFont": "YBSmallFont", "TkTooltipFont": "YBSmallFont",
    "TkIconFont": "YBSmallFont", "TkFixedFont": "YBBodyFont",
}
FAMILIES = ("Malgun Gothic", "맑은 고딕")


def _px(root, n: int) -> int:
    """100% 배율 픽셀 → 이 PC 픽셀."""
    try:
        f = float(root.winfo_fpixels("1i")) / 96.0
    except (tk.TclError, ValueError):
        f = 1.0
    return int(round(n * (f if f > 0 else 1.0)))


def _family(root) -> str:
    try:
        fams = set(tkfont.families(root))
        for name in FAMILIES:
            if name in fams:
                return name
    except tk.TclError:
        pass
    try:
        return tkfont.nametofont("TkDefaultFont", root).cget("family")
    except (tk.TclError, RuntimeError):
        return "TkDefaultFont"


def ensure_fonts(root) -> str:
    """이름 있는 글꼴을 만든다(이미 있으면 크기만 맞춘다)."""
    fam = _family(root)
    keep = root.__dict__.setdefault("_pdf_theme_fonts", {})   # Font 객체를 붙들어 둔다
    for name, (role, weight) in FONT_SPEC.items():
        kw = dict(family=fam, size=SIZES[role], weight=weight)
        if name in keep:
            keep[name].configure(**kw)
            continue
        try:
            f = tkfont.Font(root=root, name=name, exists=True)
            f.configure(**kw)
        except tk.TclError:
            f = tkfont.Font(root=root, name=name, **kw)
        keep[name] = f
    for name, src in TK_NAMED.items():
        try:
            f = tkfont.Font(root=root, name=src, exists=True)
            tkfont.nametofont(name, root).configure(family=fam, size=f.cget("size"),
                                                     weight=f.cget("weight"))
        except tk.TclError:
            pass
    return fam


def _linespace(root, name: str = "YBBodyFont") -> int:
    try:
        return int(tkfont.Font(root=root, name=name, exists=True).metrics("linespace"))
    except tk.TclError:
        return 20


def theme(root) -> str:
    """clam 위에 색·글꼴을 입힌다. 돌려주는 값: 글꼴 이름."""
    st = ttk.Style(root)
    s = getattr(root, "_pdf_theme", None)
    if not s:
        s = {"c": dict(COLORS)}
        root._pdf_theme = s
    c = s["c"]
    fam = ensure_fonts(root)
    try:
        st.theme_use("clam")
    except tk.TclError:
        pass
    body, bold, small, section, title = ("YBBodyFont", "YBBoldFont", "YBSmallFont",
                                         "YBSectionFont", "YBTitleFont")
    ls = _linespace(root)
    px = lambda n: _px(root, n)  # noqa: E731

    st.configure(".", background=c["bg"], foreground=c["text"], font=body, bordercolor=c["border"],
                 focuscolor=c["focus"], troughcolor=c["bg"], fieldbackground=c["surface"],
                 selectbackground=c["select"], selectforeground=c["select_text"],
                 insertcolor=c["text"], lightcolor=c["surface"], darkcolor=c["border"])
    # 바탕·카드
    st.configure("TFrame", background=c["bg"])
    st.configure("YB.Card.TFrame", background=c["surface"])
    # 글
    st.configure("TLabel", background=c["bg"], foreground=c["text"], font=body)
    st.configure("YB.Card.TLabel", background=c["surface"], foreground=c["text"], font=body)
    st.configure("YB.CardDesc.TLabel", background=c["surface"], foreground=c["muted"], font=small)
    st.configure("YB.CardTitle.TLabel", background=c["surface"], foreground=c["text"], font=section)
    st.configure("YB.ScreenTitle.TLabel", background=c["bg"], foreground=c["text"], font=title)
    st.configure("YB.ScreenDesc.TLabel", background=c["bg"], foreground=c["muted"], font=body)
    # 고르기 칸
    for name in ("TCheckbutton", "TRadiobutton"):
        st.configure(name, background=c["bg"], foreground=c["text"], font=body,
                     indicatorbackground=c["surface"], indicatorforeground=c["text"],
                     focuscolor=c["focus"])
        st.map(name, background=[("active", c["bg"])],
               indicatorbackground=[("pressed", c["select"]), ("selected", c["surface"])])
    # 단추
    vpad = max(4, (px(40) - ls) // 2 - 2)
    st.configure("TButton", padding=(px(14), vpad), background=c["surface"], foreground=c["text"],
                 borderwidth=1, bordercolor=c["input_border"], lightcolor=c["surface"],
                 darkcolor=c["surface"], font=body, width=0, anchor="center")
    st.map("TButton", background=[("disabled", c["bg"]), ("pressed", c["select"]), ("active", c["hover"])],
           foreground=[("disabled", c["muted"])], bordercolor=[("focus", c["focus"])])
    # 주 단추(화면마다 하나): 골드 + 먹색 글씨
    st.configure("Accent.TButton", background=c["accent"], foreground=c["on_accent"],
                 padding=(px(18), vpad), borderwidth=0, bordercolor=c["accent"],
                 lightcolor=c["accent"], darkcolor=c["accent"], font=bold, width=0, anchor="center")
    st.map("Accent.TButton",
           background=[("disabled", c["accent_disabled"]), ("pressed", c["accent_pressed"]),
                       ("active", c["accent_hover"])],
           foreground=[("!disabled", c["on_accent"]), ("disabled", c["muted"])],
           bordercolor=[("focus", c["focus"])])
    # 탭: 지금 탭은 하늘색, 나머지는 보조 글자색
    st.configure("Studio.Tab.TButton", background=c["surface"], foreground=c["muted"],
                 padding=(px(14), px(8)), font=body, borderwidth=0, lightcolor=c["surface"],
                 darkcolor=c["surface"], bordercolor=c["surface"])
    st.map("Studio.Tab.TButton", background=[("active", c["hover"])],
           foreground=[("active", c["text"])], bordercolor=[("focus", c["focus"])])
    st.configure("Studio.Active.TButton", background=c["select"], foreground=c["select_text"],
                 padding=(px(14), px(8)), font=bold, borderwidth=0, lightcolor=c["select"],
                 darkcolor=c["select"], bordercolor=c["select"])
    st.map("Studio.Active.TButton", background=[("active", c["select"])],
           foreground=[("active", c["select_text"])])
    # 아래 상태줄의 링크 단추: 테두리 없는 코발트 글자
    bg = c["footer"]
    st.configure("YB.LinkFoot.TButton", background=bg, foreground=c["link"],
                 padding=(px(8), max(2, vpad - 2)), font=body, borderwidth=0, relief="flat",
                 lightcolor=bg, darkcolor=bg, bordercolor=bg, width=0)
    st.map("YB.LinkFoot.TButton", background=[("active", bg), ("pressed", bg)],
           foreground=[("active", c["text"]), ("disabled", c["muted"])],
           bordercolor=[("focus", c["focus"])])
    # 거르기 칩(고른 칩 = 하늘색 + 진한 글, 나머지 = 흰 칸 + 테두리)
    st.configure("YB.Chip.TButton", background=c["surface"], foreground=c["text"],
                 padding=(px(12), max(2, vpad - 5)), font=body, borderwidth=1,
                 bordercolor=c["input_border"], lightcolor=c["surface"], darkcolor=c["surface"], width=0)
    st.map("YB.Chip.TButton", background=[("active", c["hover"])], bordercolor=[("focus", c["focus"])])
    st.configure("YB.ChipOn.TButton", background=c["select"], foreground=c["select_text"],
                 padding=(px(12), max(2, vpad - 5)), font=bold, borderwidth=1,
                 bordercolor=SELECT_LINE, lightcolor=c["select"], darkcolor=c["select"], width=0)
    st.map("YB.ChipOn.TButton", background=[("active", c["select"])],
           foreground=[("active", c["select_text"])])
    # 표 줄 안의 작은 단추
    st.configure("YB.Row.TButton", background=c["surface"], foreground=c["text"], padding=(px(8), 1),
                 font=small, borderwidth=1, bordercolor=c["input_border"], lightcolor=c["surface"],
                 darkcolor=c["surface"], width=0)
    st.map("YB.Row.TButton", background=[("active", c["hover"])], bordercolor=[("focus", c["focus"])])
    # 표
    st.configure("Treeview", background=c["surface"], fieldbackground=c["surface"], foreground=c["text"],
                 rowheight=ls + px(10), font=body, bordercolor=c["border"])
    st.map("Treeview", background=[("selected", c["select"])], foreground=[("selected", c["select_text"])])
    st.configure("Treeview.Heading", background=c["heading"], foreground=c["text"], font=bold,
                 padding=(px(8), px(7)), relief="flat", bordercolor=c["border"],
                 lightcolor=c["heading"], darkcolor=c["heading"])
    st.map("Treeview.Heading", background=[("active", c["hover"])])
    # 입력 칸
    st.configure("TEntry", fieldbackground=c["surface"], background=c["surface"], foreground=c["text"],
                 bordercolor=c["input_border"], lightcolor=c["input_border"], darkcolor=c["input_border"],
                 padding=px(5), insertcolor=c["text"], selectbackground=c["select"],
                 selectforeground=c["select_text"])
    st.map("TEntry", fieldbackground=[("readonly", c["surface"]), ("disabled", c["bg"])],
           foreground=[("disabled", c["muted"])], bordercolor=[("focus", c["focus"])],
           lightcolor=[("focus", c["focus"])], darkcolor=[("focus", c["focus"])])
    # 굴림 막대·진행 막대
    st.configure("TScrollbar", background=c["border"], troughcolor=c["bg"], bordercolor=c["border"],
                 arrowcolor=c["text"], lightcolor=c["border"], darkcolor=c["border"])
    st.map("TScrollbar", background=[("active", c["input_border"])])
    st.configure("TProgressbar", background=c["link"], troughcolor=c["heading"], bordercolor=c["border"])
    try:
        if not getattr(root, "_pdf_theme_palette", False):
            root.tk_setPalette(background=c["bg"], foreground=c["text"], highlightColor=c["focus"],
                               selectBackground=c["select"], selectForeground=c["select_text"],
                               activeBackground=c["hover"], activeForeground=c["text"],
                               insertBackground=c["text"], troughColor=c["bg"])
            root._pdf_theme_palette = True
        root.configure(background=c["bg"])
    except tk.TclError:
        pass
    icon = Path(__file__).parent / "assets" / "ui" / "app.ico"
    if icon.is_file() and os.name == "nt":
        try:
            root.iconbitmap(default=str(icon))
        except tk.TclError:
            pass
    return fam
