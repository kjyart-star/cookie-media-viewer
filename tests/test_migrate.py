from pathlib import Path

from PySide6.QtCore import QSettings

import oneview
from oneview import migrate


def _ini(p: Path) -> QSettings:
    return QSettings(str(p), QSettings.IniFormat)


def test_version_matches_pyproject():
    import tomllib

    root = Path(__file__).resolve().parent.parent
    assert tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"] == oneview.__version__


def test_fake_version(monkeypatch):
    monkeypatch.setenv("CMV_FAKE_VERSION", "0.1.9")
    assert oneview.app_version() == "0.1.9"
    monkeypatch.delenv("CMV_FAKE_VERSION")
    assert oneview.app_version() == oneview.__version__


def test_settings_copied_once(tmp_path):
    old, new = _ini(tmp_path / "old.ini"), _ini(tmp_path / "new.ini")
    old.setValue("lang", "en")
    old.setValue("keys/play", "K")
    old.sync()
    assert migrate.migrate_settings(new, old) == 2
    assert new.value("lang") == "en" and new.value("keys/play") == "K"
    old.setValue("lang", "ko")
    assert migrate.migrate_settings(new, old) == 0       # 다시 하지 않는다
    assert new.value("lang") == "en"


def test_settings_not_overwritten(tmp_path):
    old, new = _ini(tmp_path / "old.ini"), _ini(tmp_path / "new.ini")
    old.setValue("lang", "en")
    new.setValue("lang", "ko")
    new.sync()
    assert migrate.migrate_settings(new, old) == 0
    assert new.value("lang") == "ko"


def test_no_old_settings(tmp_path):
    assert migrate.migrate_settings(_ini(tmp_path / "n.ini"), _ini(tmp_path / "o.ini")) == 0


def test_cache_moved(tmp_path):
    old, new = tmp_path / "oneview", tmp_path / "L" / "CookieMediaViewer"
    (old / "thumbs").mkdir(parents=True)
    (old / "thumbs" / "a.jpg").write_bytes(b"x")
    assert migrate.migrate_cache(old, new)
    assert (new / "thumbs" / "a.jpg").exists() and not old.exists()
    assert not migrate.migrate_cache(old, new)           # 옛 폴더 없음


def test_cache_not_replaced(tmp_path):
    old, new = tmp_path / "o", tmp_path / "n"
    old.mkdir(); new.mkdir()
    assert not migrate.migrate_cache(old, new) and old.exists()
