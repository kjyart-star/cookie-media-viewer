"""사이드바: 펼쳐 둔 폴더에 새 폴더가 생기거나 이름이 바뀌어도 빈 줄이 생기지 않는다"""
import gc
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
from PySide6.QtWidgets import QApplication

from oneview.ui.sidebar import R_PATH, Sidebar


def test_merge_keeps_inserted_rows():
    QApplication.instance() or QApplication([])
    sb = Sidebar()
    it = Sidebar._mk("sub", "root", "/x", "folder", True, "fav", False)
    sb.model.appendRow(it)
    it.appendRows([Sidebar._sub(n, f"/x/{n}", True, "fav") for n in ("a", "c")])
    for names in (("a", "b", "c"), ("a", "b2", "c"), ("0", "a", "c", "d")):
        sb._merge(it, [(n, f"/x/{n}", True, False) for n in names], first=False)
        gc.collect()
        kids = [it.child(r) for r in range(it.rowCount())]
        assert None not in kids
        assert [k.data(R_PATH) for k in kids] == [f"/x/{n}" for n in names]
