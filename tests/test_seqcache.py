"""시퀀스 프레임 캐시(seqcache·exrread) 순수 로직: EXR 읽기, 용량·해상도 선택, 변환 결과, 우선순위, 청소. Qt·mpv 없이 돈다."""
import os
import struct
import sys
import time
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import seqtestdata as td  # noqa: E402

from oneview import exrread, seqcache  # noqa: E402

GB = seqcache.GB


@pytest.fixture
def root(tmp_path, monkeypatch):
    r = tmp_path / "cacheroot"
    r.mkdir()
    monkeypatch.setenv(seqcache.ENV_DIR, str(r))
    return r


def _wait(c, timeout=30):
    t0 = time.time()
    while not (c.complete or c.failed) and time.time() - t0 < timeout:
        time.sleep(0.01)


# ---------------- EXR ----------------
@pytest.mark.parametrize("comp", ["none", "zips", "zip"])
def test_exr_roundtrip(tmp_path, comp):
    rng = np.random.default_rng(3)
    img = (rng.random((37, 50, 3)) * 1.5).astype(np.float32)      # 37줄: ZIP 블록(16줄)이 딱 떨어지지 않는 경우
    p = td.write_exr(tmp_path / f"{comp}.exr", img, comp)
    info = exrread.probe(p)
    assert info.ok and (info.w, info.h) == (50, 37)
    bits = exrread.read_bits(p, info)
    assert (bits.view(np.float16) == img.astype(np.float16)).all()
    assert exrread.exceeds_one(bits)


def test_exr_unsupported_reasons(tmp_path):
    img = np.full((8, 8, 3), 0.25, np.float32)
    p = td.write_exr(tmp_path / "a.exr", img, "zip")
    raw = bytearray(p.read_bytes())
    i = raw.index(b"compression\0compression\0") + len(b"compression\0compression\0") + 4
    raw[i] = 4                                                     # PIZ
    q = tmp_path / "piz.exr"
    q.write_bytes(raw)
    info = exrread.probe(q)
    assert not info.ok and "PIZ" in info.reason
    with pytest.raises(ValueError):
        exrread.read_bits(q)
    assert not exrread.probe(tmp_path / "a.exr").reason
    bad = tmp_path / "x.exr"
    bad.write_bytes(b"not an exr file at all")
    assert not exrread.probe(bad).ok
    tiled = bytearray(raw)
    tiled[i] = 3
    tiled[5] |= 0x02                                               # 버전의 타일 비트(0x200)
    t = tmp_path / "tiled.exr"
    t.write_bytes(tiled)
    assert not exrread.probe(t).ok


def test_display_lut_is_gamma22():
    lut = exrread.display_lut()
    half = lambda v: int(np.array([v], np.float16).view(np.uint16)[0])  # noqa: E731
    assert lut[half(0.0)] == 0 and lut[half(1.0)] == 65535
    l8 = exrread.display_lut8()
    assert l8.dtype == np.uint8 and l8[half(0.0)] == 0 and l8[half(1.0)] == 255 and l8[half(3.0)] == 255 and l8[half(-1.0)] == 0
    assert abs(int(l8[half(0.5)]) - round(0.5 ** (1 / 2.2) * 255)) <= 1
    assert abs(int(lut[half(0.5)]) - round(0.5 ** (1 / 2.2) * 65535)) <= 20      # half 는 0.5 를 정확히 표현
    assert lut[half(3.0)] == 65535 and lut[half(-1.0)] == 0                      # 범위 밖은 잘림
    assert lut[0x7E00] == 0                                                      # NaN


# ---------------- 용량·해상도 ----------------
def test_frame_bytes_and_levels():
    assert seqcache.frame_bytes(3840, 2160, 1, False) == 3840 * 2160 * 3 + seqcache.PPM_HEADER
    assert seqcache.frame_bytes(3840, 2160, 2, True) == 1920 * 1080 * 6 + seqcache.PPM_HEADER
    assert seqcache.frame_bytes(101, 51, 2, False) == 51 * 26 * 3 + seqcache.PPM_HEADER      # 올림
    # 4K 8bit 120장: 전체 3.0GB, 1/2 0.75GB, 1/4 0.19GB
    assert seqcache.pick_level(3840, 2160, False, 120, 4 * GB) == 1
    assert seqcache.pick_level(3840, 2160, False, 120, 2 * GB) == 2
    assert seqcache.pick_level(3840, 2160, False, 120, 0.5 * GB) == 4
    assert seqcache.pick_level(3840, 2160, False, 120, 0.1 * GB) is None
    assert seqcache.pick_level(3840, 2160, True, 120, 4 * GB) == 2               # 16bit EXR 는 전체 6GB -> 1/2


def test_effective_limit(monkeypatch, root):
    monkeypatch.setattr(seqcache, "free_bytes", lambda _p: 100 * GB)
    assert seqcache.effective_limit(0) == 4 * GB                                  # 자동: min(4GB, 30%=30GB)
    monkeypatch.setattr(seqcache, "free_bytes", lambda _p: 10 * GB)
    assert seqcache.effective_limit(0) == int(3 * GB)                             # 30% = 3GB
    assert seqcache.effective_limit(6 * GB) == 6 * GB                             # 지정값(빈 공간 - 2GB 이내)
    assert seqcache.effective_limit(20 * GB) == 8 * GB                            # 빈 공간 - 2GB 로 제한
    monkeypatch.setattr(seqcache, "free_bytes", lambda _p: 1 * GB)
    assert seqcache.effective_limit(4 * GB) == 0                                  # 2GB 미만이면 쓸 수 없음


def test_probe(tmp_path):
    jp = td.write_seq(tmp_path / "j", 3, 64, 48, "jpg")
    pr = seqcache.probe(jp[0])
    assert pr.ok and (pr.w, pr.h, pr.deep, pr.exr) == (64, 48, False, False)
    # 알파가 있는 PNG, 16bit PNG, 지원하지 않는 확장자
    from PIL import Image

    Image.new("RGBA", (8, 8), (1, 2, 3, 100)).save(tmp_path / "a.png")
    assert not seqcache.probe(tmp_path / "a.png").ok
    Image.new("I;16", (8, 8)).save(tmp_path / "g16.png")
    assert not seqcache.probe(tmp_path / "g16.png").ok
    (tmp_path / "x.dpx").write_bytes(b"0")
    assert not seqcache.probe(tmp_path / "x.dpx").ok
    ex = td.write_exr(tmp_path / "e.exr", np.zeros((4, 6, 3), np.float32), "zip")
    pe = seqcache.probe(ex)
    assert pe.ok and not pe.deep and pe.exr and (pe.w, pe.h) == (6, 4)


# ---------------- 변환 ----------------
def _ppm(path: Path):
    b = path.read_bytes()
    head = b.split(b"\n", 3)
    assert head[0] == b"P6"
    w, h = map(int, head[1].split())
    maxv = int(head[2])
    body = b[len(head[0]) + len(head[1]) + len(head[2]) + 3:]
    return w, h, maxv, body


def test_convert_png_exact(tmp_path, root):
    fs = td.write_seq(tmp_path / "p", 4, 96, 64, "png")
    pr = seqcache.probe(fs[0])
    c = seqcache.SeqCache(fs, pr, 1, root, threads=2)
    c.start()
    _wait(c)
    assert c.complete and c.done == 4 and not c.error
    w, h, maxv, body = _ppm(c.cache_files[2])
    assert (w, h, maxv) == (96, 64, 255)
    from PIL import Image

    ref = np.asarray(Image.open(fs[2]).convert("RGB"))
    assert (np.frombuffer(body, np.uint8).reshape(h, w, 3) == ref).all()           # PNG 는 비손실 -> 같은 값
    assert c.bytes_done == sum(f.stat().st_size for f in c.folder.glob("fr_*.ppm"))
    c.stop()
    assert not c.folder.exists()


def test_convert_jpeg_levels(tmp_path, root):
    fs = td.write_seq(tmp_path / "j", 3, 101, 51, "jpg")                            # 홀수 크기
    pr = seqcache.probe(fs[0])
    for lv, (ew, eh) in ((1, (101, 51)), (2, (51, 26)), (4, (26, 13))):
        c = seqcache.SeqCache(fs, pr, lv, root, threads=2)
        c.start()
        _wait(c)
        assert c.complete, c.error
        w, h, _m, body = _ppm(c.cache_files[0])
        assert (w, h) == (ew, eh) and len(body) == w * h * 3
        assert (c.cw, c.ch) == (ew, eh)
        c.stop()


def test_convert_exr_values(tmp_path, root):
    rng = np.random.default_rng(5)
    img = rng.random((20, 30, 3)).astype(np.float32)
    img[0, 0] = 2.5                                                                  # 1.0 넘는 하이라이트
    fs = [td.write_exr(tmp_path / f"e_{i}.exr", img, "zip") for i in range(3)]
    pr = seqcache.probe(fs[0])
    c = seqcache.SeqCache(fs, pr, 1, root, threads=2)
    c.start()
    _wait(c)
    assert c.complete and c.clipped
    w, h, maxv, body = _ppm(c.cache_files[1])
    assert (w, h, maxv) == (30, 20, 255)                                             # EXR 도 8bit(감마 2.2 적용)
    got = np.frombuffer(body, np.uint8).reshape(h, w, 3).astype(np.float64) / 255
    want = np.clip(img.astype(np.float16).astype(np.float64), 0, 1) ** (1 / 2.2)
    assert np.abs(got - want).max() < 2 / 255                                       # 허용 오차: 255 단계로 2 이내
    c.stop()
    c2 = seqcache.SeqCache(fs, pr, 2, root, threads=2)
    c2.start()
    _wait(c2)
    w, h, _m, _b = _ppm(c2.cache_files[0])
    assert (w, h) == (15, 10)
    c2.stop()


def test_missing_frames_share_cache_file(tmp_path, root):
    fs = td.write_seq(tmp_path / "m", 3, 32, 32, "png")
    frames = [fs[0], fs[0], fs[1], fs[1], fs[1], fs[2]]                              # 누락 프레임 = 직전 파일 반복
    c = seqcache.SeqCache(frames, seqcache.probe(fs[0]), 1, root, threads=2)
    assert c.total == 3 and len(c.cache_files) == 6
    assert c.cache_files[0] == c.cache_files[1] and c.cache_files[2] == c.cache_files[4]
    c.start()
    _wait(c)
    assert c.complete and c.done == 3
    assert all(c.done_frames()) and c.frame_done(4)
    lst = c.write_list(c.folder / "list.txt")
    assert len(lst.read_text().splitlines()) == 6
    c.stop()


def test_prioritize_converts_from_position(tmp_path, root):
    fs = td.write_seq(tmp_path / "pr", 12, 32, 32, "png")
    c = seqcache.SeqCache(fs, seqcache.probe(fs[0]), 1, root, threads=1)
    c.folder.mkdir(parents=True)
    c.prioritize(8)
    assert list(c._todo) == [8, 9, 10, 11, 0, 1, 2, 3, 4, 5, 6, 7]                   # 8 부터 끝까지, 그다음 앞쪽
    c._ready[9] = 1                                                                  # 이미 만든 것은 건너뜀
    c.prioritize(10)
    assert list(c._todo)[:3] == [10, 11, 0] and 9 not in c._todo
    c.stop()


def test_pool_follows_priority(tmp_path, root):
    fs = td.write_seq(tmp_path / "pf", 30, 64, 64, "png")
    c = seqcache.SeqCache(fs, seqcache.probe(fs[0]), 1, root, threads=1)
    c.start(near=20)
    deadline = time.time() + 20
    while c.done < 3 and time.time() < deadline:
        time.sleep(0.005)
    assert c.frame_done(20)                                                          # 20 번 근처부터 만들었다
    c.stop()


def test_failed_frame_sets_error(tmp_path, root):
    fs = td.write_seq(tmp_path / "bad", 4, 32, 32, "png")
    fs[2].write_bytes(b"broken")
    c = seqcache.SeqCache(fs, seqcache.probe(fs[0]), 1, root, threads=1)
    c.start()
    _wait(c)
    assert c.failed and not c.complete and "fr_0003" in c.error
    c.stop()


# ---------------- 폴더·청소 ----------------
def test_cache_root_env_and_default(monkeypatch, tmp_path):
    monkeypatch.setenv(seqcache.ENV_DIR, str(tmp_path / "iso"))
    assert seqcache.cache_root() == tmp_path / "iso"
    monkeypatch.delenv(seqcache.ENV_DIR)
    assert seqcache.cache_root().name                                                # QStandardPaths 또는 임시 폴더


def test_cleanup_stale(root):
    dead = root / f"{seqcache.PREFIX}dead"
    dead.mkdir()
    (dead / ".pid").write_text("999999")
    nopid = root / f"{seqcache.PREFIX}nopid"
    nopid.mkdir()
    mine = root / f"{seqcache.PREFIX}mine"
    mine.mkdir()
    (mine / ".pid").write_text(str(os.getpid()))
    other = root / "other-folder"
    other.mkdir()
    (dead / "fr_000000.ppm").write_bytes(b"x")
    assert seqcache.cleanup_stale(root) == 2
    assert not dead.exists() and not nopid.exists()
    assert mine.exists() and other.exists()                                          # 살아 있는 프로세스·남의 폴더는 그대로


def test_controller_runs():
    from oneview.ui.seqcachectl import _runs

    assert _runs([True, True, False, True, False, False, True]) == [(0, 1), (3, 3), (6, 6)]
    assert _runs([False, False]) == [] and _runs([True]) == [(0, 0)]
