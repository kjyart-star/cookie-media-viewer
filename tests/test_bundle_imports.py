"""PyInstaller 묶음에서 뺀 Qt 모듈(packaging/oneview.spec 의 EXCLUDES)을 앱 코드가 쓰지 않는지 확인한다.
개발 환경에는 있어서 모르고 지나가다 설치본에서만 ModuleNotFoundError 가 나는 일을 막는다."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_no_excluded_qt_modules_imported():
    spec = (ROOT / "packaging" / "oneview.spec").read_text(encoding="utf-8")
    block = spec[spec.index("EXCLUDES = ["):spec.index("]", spec.index("EXCLUDES = ["))]
    excluded = set(re.findall(r'"PySide6\.(\w+)"', block))
    assert "QtTest" in excluded and len(excluded) > 10
    bad = []
    for f in (ROOT / "src" / "oneview").rglob("*.py"):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            m = re.match(r"\s*(?:from|import)\s+PySide6\.(\w+)", line)
            if m and m.group(1) in excluded:
                bad.append(f"{f.relative_to(ROOT)}:{n} {line.strip()}")
    assert not bad, bad
