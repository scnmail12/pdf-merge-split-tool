"""알맹이 시험. 시험용 PDF 는 그때그때 지어 만든다(실제 자료 없음)."""
import hashlib
import os
import tempfile
import unittest
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject, NameObject,
                           NumberObject, TextStringObject)

from pdftool.core import (MergeItem, PdfToolError, default_merge_name, extract_pages, format_pages,
                          inspect_pdf, merge_pdfs, parse_pages, split_ranges)


def make_pdf(path, n, tag, outline=(), sign=False, password=None):
    """outline: [(제목, 0부터 센 쪽, [아래 북마크…]), …]"""
    w = PdfWriter()
    for i in range(n):
        page = w.add_blank_page(200, 200)
        s = DecodedStreamObject()
        s.set_data(f"BT /F1 12 Tf 10 100 Td ({tag}-{i + 1}) Tj ET".encode())
        page[NameObject("/Contents")] = w._add_object(s)

    def add(items, parent):
        for title, pg, kids in items:
            ref = w.add_outline_item(title, pg, parent=parent)
            add(kids, ref)
    add(outline, None)
    if sign:
        sig_v = DictionaryObject({NameObject("/Type"): NameObject("/Sig"),
                                  NameObject("/Filter"): NameObject("/Adobe.PPKLite")})
        field = DictionaryObject({NameObject("/FT"): NameObject("/Sig"),
                                  NameObject("/T"): TextStringObject("서명1"),
                                  NameObject("/V"): w._add_object(sig_v)})
        acro = DictionaryObject({NameObject("/Fields"): ArrayObject([w._add_object(field)]),
                                 NameObject("/SigFlags"): NumberObject(3)})
        w._root_object[NameObject("/AcroForm")] = w._add_object(acro)
    if password:
        w.encrypt(password)
    with open(path, "wb") as fh:
        w.write(fh)
    return path


def page_hashes(path):
    r = PdfReader(path)
    return [hashlib.sha256(p.get_contents().get_data()).hexdigest() for p in r.pages]


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def outline_tree(path):
    r = PdfReader(path)

    def walk(items):
        out, last = [], None
        for it in items:
            if isinstance(it, list):
                last[2].extend(walk(it))
            else:
                last = (str(it.title), r.get_destination_page_number(it), [])
                out.append(last)
        return out
    return walk(r.outline)


class ParsePagesTest(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(parse_pages("전체", 4), [0, 1, 2, 3])
        self.assertEqual(parse_pages("", 2), [0, 1])
        self.assertEqual(parse_pages("전체(8)", 3), [0, 1, 2])
        self.assertEqual(parse_pages("1-3, 7", 8), [0, 1, 2, 6])
        self.assertEqual(parse_pages("7,1~2", 8), [6, 0, 1])
        self.assertEqual(parse_pages("5-3", 5), [4, 3, 2])
        self.assertEqual(parse_pages("2쪽", 3), [1])

    def test_errors(self):
        for bad in ("0", "9", "1-x", "가나"):
            with self.assertRaises(PdfToolError):
                parse_pages(bad, 8)

    def test_ranges_text(self):
        self.assertEqual(split_ranges([0, 1, 2, 6, 8, 9]), [[0, 1, 2], [6], [8, 9]])
        self.assertEqual(format_pages([0, 1, 2, 6]), "1-3,7")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def no_temp_left(self):
        self.assertEqual([p.name for p in self.d.iterdir() if p.suffix == ".tmp"], [])


class MergeTest(Base):
    def setUp(self):
        super().setUp()
        self.a = make_pdf(self.d / "가상A.pdf", 5, "A",
                          outline=[("1장", 0, [("1절", 1, [])]), ("2장", 3, [("2절", 4, [])])])
        self.b = make_pdf(self.d / "가상B.pdf", 4, "B", outline=[("머리말", 2, [])])
        self.c = make_pdf(self.d / "가상C.pdf", 3, "C")

    def test_order_pages_and_content(self):
        before = {p: file_hash(p) for p in (self.a, self.b, self.c)}
        ha, hb, hc = page_hashes(self.a), page_hashes(self.b), page_hashes(self.c)
        out = self.d / "결과.pdf"
        res = merge_pdfs([MergeItem(str(self.c), "3,1"), MergeItem(str(self.a), "1-3"),
                          MergeItem(str(self.b), "전체")], str(out))
        self.assertEqual(res.pages, 9)
        self.assertEqual(page_hashes(res.path), [hc[2], hc[0], ha[0], ha[1], ha[2], *hb])
        for p, h in before.items():
            self.assertEqual(file_hash(p), h, "원본이 바뀌면 안 됨")
        self.no_temp_left()

    def test_bookmarks_auto_and_original(self):
        out = self.d / "결과.pdf"
        res = merge_pdfs([MergeItem(str(self.a), "1-3", "계약서"), MergeItem(str(self.b), "", "")],
                         str(out))
        tree = outline_tree(res.path)
        # A: 2장(4쪽)·2절(5쪽)은 빠진 쪽이라 버림. B: 머리말 3쪽 → 합친 문서 3+3=6번째(0부터 5)
        self.assertEqual(tree, [("계약서", 0, [("1장", 0, [("1절", 1, [])])]),
                                ("가상B", 3, [("머리말", 5, [])])])
        self.assertEqual(res.bookmarks, 5)

    def test_bookmark_options(self):
        res = merge_pdfs([MergeItem(str(self.a)), MergeItem(str(self.b))], str(self.d / "r.pdf"),
                         keep_original_bookmarks=False)
        self.assertEqual(outline_tree(res.path), [("가상A", 0, []), ("가상B", 5, [])])
        res2 = merge_pdfs([MergeItem(str(self.a), "4-5")], str(self.d / "r2.pdf"),
                          auto_bookmarks=False)
        self.assertEqual(outline_tree(res2.path), [("2장", 0, [("2절", 1, [])])])

    def test_refuse_same_path_and_never_overwrite(self):
        with self.assertRaises(PdfToolError):
            merge_pdfs([MergeItem(str(self.a)), MergeItem(str(self.b))], str(self.a))
        with self.assertRaises(PdfToolError):
            merge_pdfs([MergeItem(str(self.a))], str(self.d / "결과.txt"))
        out = self.d / "있던파일.pdf"
        out.write_bytes(b"keep me")
        res = merge_pdfs([MergeItem(str(self.c))], str(out))
        self.assertEqual(out.read_bytes(), b"keep me")
        self.assertEqual(Path(res.path).name, "있던파일 (2).pdf")

    def test_encrypted_broken_signed(self):
        enc = make_pdf(self.d / "암호.pdf", 2, "E", password="pw")
        bad = self.d / "망가짐.pdf"
        bad.write_bytes(b"%PDF-1.7\nnot really a pdf")
        sig = make_pdf(self.d / "서명.pdf", 2, "S", sign=True)
        self.assertTrue(inspect_pdf(str(enc)).encrypted)
        self.assertTrue(inspect_pdf(str(bad)).broken)
        info = inspect_pdf(str(sig))
        self.assertTrue(info.signed)
        self.assertIn("서명 효력 없음", info.status)
        self.assertFalse(inspect_pdf(str(self.c)).signed)
        res = merge_pdfs([MergeItem(str(enc)), MergeItem(str(self.c)), MergeItem(str(bad)),
                          MergeItem(str(sig))], str(self.d / "r.pdf"))
        self.assertEqual(res.pages, 5)
        self.assertEqual(len(res.skipped), 2)
        with self.assertRaises(PdfToolError):
            merge_pdfs([MergeItem(str(enc))], str(self.d / "r3.pdf"))
        with self.assertRaises(PdfToolError):
            merge_pdfs([MergeItem(str(enc)), MergeItem(str(self.c))], str(self.d / "r4.pdf"),
                       skip_unusable=False)

    def test_mismatch_keeps_result_and_reports(self):
        from unittest import mock
        import pdftool.core as core
        with mock.patch.object(core, "_count_outline", return_value=99):
            res = merge_pdfs([MergeItem(str(self.c))], str(self.d / "대조.pdf"))
        self.assertTrue(Path(res.path).is_file(), "결과 파일은 지우지 않음")
        self.assertIn("대조가 맞지 않습니다", res.mismatch)
        ok = merge_pdfs([MergeItem(str(self.c))], str(self.d / "대조2.pdf"))
        self.assertEqual(ok.mismatch, "")

    def test_default_name(self):
        import datetime as dt
        self.assertTrue(default_merge_name(self.d, dt.datetime(2026, 12, 5, 20, 40))
                        .endswith("합친문서_20261205_2040.pdf"))


class ExtractTest(Base):
    def setUp(self):
        super().setUp()
        self.src = make_pdf(self.d / "가상내역.pdf", 8, "X",
                            outline=[("총괄", 0, []), ("집계", 3, [("세부", 4, [])]), ("끝", 7, [])])
        self.h = page_hashes(self.src)
        self.before = file_hash(self.src)

    def test_one_file(self):
        [res] = extract_pages(str(self.src), [0, 1, 2, 6])
        self.assertEqual(Path(res.path).name, "가상내역_1-3,7쪽.pdf")
        self.assertEqual(page_hashes(res.path), [self.h[0], self.h[1], self.h[2], self.h[6]])
        self.assertEqual(outline_tree(res.path), [("총괄", 0, [])])
        self.assertEqual(file_hash(self.src), self.before)
        self.no_temp_left()

    def test_child_kept_when_parent_dropped(self):
        [res] = extract_pages(str(self.src), [4, 7])
        self.assertEqual(outline_tree(res.path), [("세부", 0, []), ("끝", 1, [])])

    def test_each_and_ranges(self):
        each = extract_pages(str(self.src), [0, 1, 6], mode="each")
        self.assertEqual([r.pages for r in each], [1, 1, 1])
        self.assertEqual([Path(r.path).name for r in each],
                         ["가상내역_1쪽.pdf", "가상내역_2쪽.pdf", "가상내역_7쪽.pdf"])
        ranges = extract_pages(str(self.src), [0, 1, 6], mode="ranges")
        self.assertEqual([r.pages for r in ranges], [2, 1])
        self.assertEqual(page_hashes(ranges[0].path), self.h[0:2])
        self.assertEqual(file_hash(self.src), self.before)

    def test_refuse(self):
        with self.assertRaises(PdfToolError):
            extract_pages(str(self.src), [0], out_path=str(self.src))
        with self.assertRaises(PdfToolError):
            extract_pages(str(self.src), [8])
        with self.assertRaises(PdfToolError):
            extract_pages(str(self.src), [])
        enc = make_pdf(self.d / "암호.pdf", 2, "E", password="pw")
        with self.assertRaises(PdfToolError):
            extract_pages(str(enc), [0])


if __name__ == "__main__":
    unittest.main()
