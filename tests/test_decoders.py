import os
import time

import pytest

from oneview import decoders


def test_cache_key_deterministic_and_sensitive(tmp_path):
    a = tmp_path / "a.cr2"
    a.write_bytes(b"x" * 10)
    k = decoders.cache_key(a, ".tif")
    assert k == decoders.cache_key(a, ".tif")
    assert k.endswith(".tif") and len(k) == 24 + 4
    # 크기 변화
    a.write_bytes(b"x" * 11)
    k2 = decoders.cache_key(a, ".tif")
    assert k2 != k
    # mtime 변화
    st = a.stat()
    os.utime(a, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    k3 = decoders.cache_key(a, ".tif")
    assert k3 != k2
    # 경로 변화
    b = tmp_path / "b.cr2"
    b.write_bytes(b"x" * 11)
    os.utime(b, ns=(st.st_atime_ns, a.stat().st_mtime_ns))
    assert decoders.cache_key(b, ".tif") != k3


def test_prune_oldest_first_keeps_protected(tmp_path):
    now = time.time()
    names = ["old", "mid", "new", "keep"]
    for i, n in enumerate(names):
        f = tmp_path / n
        f.write_bytes(b"x" * 100)
        os.utime(f, (now - 1000 + i, now - 1000 + i))
    # keep 은 가장 오래된 것으로 만들되 보존
    os.utime(tmp_path / "keep", (now - 5000, now - 5000))
    decoders.prune_cache(tmp_path, limit=250, keep=tmp_path / "keep")
    left = {p.name for p in tmp_path.iterdir()}
    assert left == {"keep", "new"}


def test_prune_under_limit_noop(tmp_path):
    (tmp_path / "a").write_bytes(b"x" * 10)
    decoders.prune_cache(tmp_path, limit=1000)
    assert (tmp_path / "a").exists()


@pytest.mark.parametrize(
    "name,expected",
    [
        ("a.cr2", True), ("a.CR3", True), ("a.nef", True), ("a.arw", True), ("a.dng", True),
        ("a.raf", True), ("a.orf", True), ("a.rw2", True), ("a.pef", True), ("a.srw", True),
        ("a.heic", False), ("a.psd", False), ("a.svg", False), ("a.png", False), ("noext", False),
    ],
)
def test_needs_fallback(name, expected):
    assert decoders.needs_fallback(name) is expected


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(decoders, "cache_dir", lambda: tmp_path / "cache")
    return tmp_path / "cache"


def test_missing_libraries_return_none(tmp_path, cache, monkeypatch):
    for name in ("rawpy", "pillow_heif", "psd_tools"):
        monkeypatch.setattr(decoders, name, None)
    for ext in ("cr2", "heic", "psd"):
        f = tmp_path / f"a.{ext}"
        f.write_bytes(b"junk")
        assert decoders.fallback_decode(f) is None


def test_garbage_and_missing_and_unsupported_return_none(tmp_path, cache):
    for ext in ("cr2", "heic", "psd", "svg", "png"):
        f = tmp_path / f"g.{ext}"
        f.write_bytes(b"not an image")
        assert decoders.fallback_decode(f) is None
    assert decoders.fallback_decode(tmp_path / "nope.cr2") is None


def test_svg_without_qapp_returns_none(tmp_path, cache):
    from PySide6.QtGui import QGuiApplication

    if QGuiApplication.instance() is not None:
        pytest.skip("QGuiApplication 이 이미 있음")
    f = tmp_path / "a.svg"
    f.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"/>')
    assert decoders.fallback_decode(f) is None


def test_heic_roundtrip(tmp_path, cache):
    if decoders.pillow_heif is None or decoders.Image is None:
        pytest.skip("pillow-heif 없음")
    from PIL import Image

    decoders.pillow_heif.register_heif_opener()
    src = tmp_path / "a.heic"
    try:
        Image.new("RGB", (16, 8), (200, 30, 40)).save(src, format="HEIF")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"HEIC 인코더 사용 불가: {e}")
    out = decoders.fallback_decode(src)
    assert out is not None and out.suffix == ".png"
    with Image.open(out) as im:
        assert im.size == (16, 8)
    # 캐시 히트: 같은 경로
    assert decoders.fallback_decode(src) == out


def test_psd_roundtrip(tmp_path, cache):
    if decoders.psd_tools is None:
        pytest.skip("psd-tools 없음")
    from PIL import Image
    from psd_tools import PSDImage

    src = tmp_path / "a.psd"
    try:
        psd = PSDImage.frompil(Image.new("RGB", (12, 6), (10, 200, 30)))
        psd.save(str(src))
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"PSD 쓰기 불가: {e}")
    out = decoders.fallback_decode(src)
    assert out is not None
    with Image.open(out) as im:
        assert im.size == (12, 6)
