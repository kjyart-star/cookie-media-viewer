"""파인더식 파일 작업의 순수 로직: 이름 검사·휴지통 확인 문구·즐겨찾기/최근 따라가기(휴지통·클립보드는 건드리지 않는다)."""
from pathlib import Path

from oneview.ui import fileops, places


class FakeCfg:
    def __init__(self):
        self.d = {}

    def value(self, k, default=None):
        return self.d.get(k, default)

    def setValue(self, k, v):
        self.d[k] = v


def test_name_error(tmp_path):
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    a.write_bytes(b"x"); b.write_bytes(b"x")
    assert fileops.name_error(tmp_path, a, "b.png")           # 같은 이름 있음
    assert fileops.name_error(tmp_path, a, "")
    assert fileops.name_error(tmp_path, a, "x/y.png")
    assert fileops.name_error(tmp_path, a, "c.png") is None
    assert fileops.name_error(tmp_path, a, "A.png") is None   # 대소문자만 바꾸기는 같은 파일


def test_trash_text_counts():
    assert "3" in fileops.trash_text([("s", 3, False)])
    t = fileops.trash_text([("a", 0, False), ("b", 5, False), ("d", 0, True)])
    assert "3" in t and "5" in t


def test_places_follow():
    cfg = FakeCfg()
    cfg.d[places.FAV_KEY] = ["/x/a", "/x/a/sub", "/y"]
    cfg.d[places.RECENT_KEY] = ["/x/a/sub"]
    fileops.places_follow(cfg, "/x/a", "/x/b")
    assert cfg.d[places.FAV_KEY] == ["/x/b", "/x/b/sub", "/y"] and cfg.d[places.RECENT_KEY] == ["/x/b/sub"]
    fileops.places_follow(cfg, "/x/b", None)
    assert cfg.d[places.FAV_KEY] == ["/y"] and cfg.d[places.RECENT_KEY] == []


def test_prune_recent(tmp_path):
    cfg = FakeCfg()
    cfg.d[places.RECENT_KEY] = [str(tmp_path), str(tmp_path / "gone")]
    assert places.prune_recent(cfg) == 1 and cfg.d[places.RECENT_KEY] == [str(tmp_path)]
