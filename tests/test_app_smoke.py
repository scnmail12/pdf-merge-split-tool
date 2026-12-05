"""화면 연기 시험: 창을 띄워 넣기·순서·쪽 칸·저장까지 함수로 불러 본다(마우스 조작 없음)."""
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

from tests.test_core import file_hash, make_pdf, outline_tree, page_hashes


def pump(root, cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        root.update()
        if cond():
            return True
        time.sleep(0.02)
    return False


class AppSmokeTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:  # 화면 없는 곳
            self.skipTest(str(exc))
        self.root.withdraw()
        from pdftool.app import App
        self.app = App(self.root)
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        # 미리보기 그림 스레드가 시험 PDF 를 다 읽고 닫을 때까지(최대 10초) 기다린 뒤 임시 폴더를 지운다.
        # Windows 는 열려 있는 파일을 지울 수 없다. 그래도 지우지 못하면 시험이 실패한다.
        thumbs = self.app.thumbs
        thumbs.cancel()
        pump(self.root, lambda: not thumbs._busy, timeout=10.0)
        self.root.destroy()
        self.tmp.cleanup()

    def test_merge_flow(self):
        a = make_pdf(self.d / "가상A.pdf", 3, "A", outline=[("가", 1, [])])
        b = make_pdf(self.d / "가상B.pdf", 2, "B")
        enc = make_pdf(self.d / "가상C.pdf", 2, "C", password="pw")
        before = [file_hash(p) for p in (a, b, enc)]
        m = self.app.merge
        m.add_paths([str(self.d)])          # 폴더째 → 이름순
        self.assertTrue(pump(self.root, lambda: len(m.items) == 3))
        self.assertEqual([Path(it["path"]).name for it in m.items], ["가상A.pdf", "가상B.pdf", "가상C.pdf"])
        m.refresh(select=1)
        m.move("top")                       # B 를 맨 위로
        self.assertEqual(Path(m.items[0]["path"]).name, "가상B.pdf")
        m.items[1]["pages"] = "9"           # 틀린 쪽 → 저장 잠금
        m.refresh()
        self.assertIn("disabled", m.save_btn.state())
        m.items[1]["pages"] = "2-3"
        m.items[1]["title"] = "에이"
        m.refresh()
        self.assertNotIn("disabled", m.save_btn.state())
        out = self.d / "out" / "합침.pdf"
        out.parent.mkdir()
        m.out_var.set(str(out))
        with mock.patch("pdftool.app.messagebox.askyesno", return_value=True) as ask:
            m.save()
            self.assertTrue(pump(self.root, lambda: "저장했습니다" in m.result_var.get()))
            self.assertTrue(ask.called)     # 암호 파일 빼고 진행할지 물음
        self.assertEqual(page_hashes(out), page_hashes(b) + page_hashes(a)[1:3])
        self.assertEqual(outline_tree(out), [("가상B", 0, []), ("에이", 2, [("가", 2, [])])])
        self.assertEqual([file_hash(p) for p in (a, b, enc)], before)

    def test_merge_cancel_on_locked(self):
        make_pdf(self.d / "가상C.pdf", 2, "C", password="pw")
        make_pdf(self.d / "가상D.pdf", 2, "D")
        m = self.app.merge
        m.add_paths([str(self.d)])
        self.assertTrue(pump(self.root, lambda: len(m.items) == 2))
        m.out_var.set(str(self.d / "x.pdf"))
        with mock.patch("pdftool.app.messagebox.askyesno", return_value=False):
            m.save()
        self.root.update()
        self.assertFalse((self.d / "x.pdf").exists())

    def test_extract_flow(self):
        src = make_pdf(self.d / "가상X.pdf", 6, "X")
        e = self.app.extract
        self.app.show("extract")
        e.open_file(str(src))
        e.range_var.set("2-3, 6")
        e.apply_range()
        self.assertEqual(sorted(e.selected), [1, 2, 5])
        e.mode.set("ranges")
        e.save()
        self.assertTrue(pump(self.root, lambda: "저장했습니다" in e.result_var.get()))
        self.assertTrue((self.d / "가상X_2-3쪽.pdf").is_file())
        self.assertTrue((self.d / "가상X_6쪽.pdf").is_file())


if __name__ == "__main__":
    unittest.main()
