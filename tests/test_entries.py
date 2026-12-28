from pathlib import Path

from PySide6.QtCore import QSettings

from oneview.ui.entries import folder_prefs, list_entries, seq_id


def touch(folder: Path, names):
    for n in names:
        (folder / n).write_bytes(b"x")


def _mk(tmp_path):
    touch(tmp_path, [f"a_{i:04d}.png" for i in range(1, 5)] + [f"b.{i:03d}.png" for i in range(1, 4)] + ["c.mp4"])


def test_list_entries_default_groups(tmp_path):
    _mk(tmp_path)
    es = list_entries(tmp_path)
    assert [e.kind for e in es] == ["seq", "seq", "video"]


def test_list_entries_group_off_all_singles(tmp_path):
    _mk(tmp_path)
    es = list_entries(tmp_path, group=False)
    assert len(es) == 8 and {e.kind for e in es} == {"image", "video"}


def test_list_entries_expand_one_sequence(tmp_path):
    _mk(tmp_path)
    es = list_entries(tmp_path)
    sid = seq_id(es[0].seq)
    es2 = list_entries(tmp_path, expand={sid})
    kinds = [e.kind for e in es2]
    assert kinds.count("seq") == 1 and kinds.count("image") == 4 and kinds[-1] == "video"
    assert [e.path.name for e in es2 if e.kind == "image"] == [f"a_{i:04d}.png" for i in range(1, 5)]
    assert all(e.seq is None for e in es2 if e.kind == "image")


def test_folder_prefs_roundtrip_and_isolation(tmp_path):
    ini = tmp_path / "s.ini"
    st = QSettings(str(ini), QSettings.IniFormat)
    pr = folder_prefs(st)
    f1, f2 = tmp_path / "x", tmp_path / "y"
    assert not pr.group(f1) and pr.expand(f1) == frozenset()     # 기본은 낱장
    pr.set_group(f1, True)
    assert pr.group(f1) and not pr.group(f2)
    sid = ("a", "_", ".png", 4)
    pr.set_expanded(f1, sid, True)
    pr.set_expanded(f2, ("b", ".", ".png", 3), True)
    st.sync()
    pr2 = folder_prefs(QSettings(str(ini), QSettings.IniFormat))   # 다시 읽어도 남는다(목록 1개짜리도)
    assert pr2.group(f1) and not pr2.group(f2)
    assert pr2.expand(f1) == {sid}
    assert pr2.expand(f2) == {("b", ".", ".png", 3)}
    pr2.set_group(f1, False)
    pr2.set_expanded(f1, sid, False)
    assert not pr2.group(f1) and pr2.expand(f1) == frozenset()


def test_old_group_off_list_is_not_read(tmp_path):
    st = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    st.setValue("seq_group_off", [str(tmp_path / "x")])
    pr = folder_prefs(st)
    assert not pr.group(tmp_path / "x") and not pr.group(tmp_path / "y")


def test_folder_prefs_kwargs_feed_list_entries(tmp_path):
    _mk(tmp_path)
    pr = folder_prefs(None)
    assert len(list_entries(tmp_path, **pr.kwargs(tmp_path))) == 8
    pr.set_group(tmp_path, True)
    assert len(list_entries(tmp_path, **pr.kwargs(tmp_path))) == 3
