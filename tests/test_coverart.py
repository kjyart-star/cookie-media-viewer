"""앨범 그림: 형식별 읽기·태그(CP949 로 잘못 적힌 ID3 포함)·깨진 파일, 배치, 썸네일 캐시, 재생 끝·반복, 뷰어 화면 픽셀.
파일은 ffmpeg 로 만든 소리에 직접 만든 단색 그림을 넣는다."""
import base64
import os
import shutil
import struct
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
import pytest
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from oneview.canvas import Canvas, _Slot
from oneview.player import Player
from oneview.ui import coverart as C
from oneview.ui import thumbs
from oneview.ui import waveform as W
from oneview.ui.overlay import SlotOverlay

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg 필요")
RED, GREEN, BLUE = "#e00000", "#00c000", "#0000e0"
TAGS = ("봄날의 노래", "さくら", "첫 앨범")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _ff(*args):
    subprocess.run([FFMPEG, "-v", "error", "-y", *map(str, args)], check=True)


def _img(color: str, fmt: str = "PNG", w: int = 300, h: int = 300) -> bytes:
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(QColor(color))
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    assert img.save(buf, fmt, 95)
    return bytes(data)


def _apic(data: bytes, kind: int = 3, mime: str = "image/png") -> tuple[str, bytes]:
    return "APIC", b"\0" + mime.encode() + b"\0" + bytes([kind]) + b"\0" + data


def _text(fid: str, s: str, enc: str = "utf-16") -> tuple[str, bytes]:
    """enc='cp949' 면 Latin-1(0) 이라고 표시하고 CP949 바이트를 적는다(옛 한글 mp3)"""
    return fid, (b"\0" + s.encode(enc)) if enc != "utf-16" else (b"\1" + s.encode("utf-16"))


def _mp3(path: Path, frames=(), sec: float = 2.0) -> Path:
    raw = path.with_suffix(".raw.mp3")
    _ff("-f", "lavfi", "-i", f"sine=d={sec}", "-c:a", "libmp3lame", "-id3v2_version", "0", "-write_id3v1", "0", raw)
    body = b"".join(f.encode() + struct.pack(">I", len(d)) + b"\0\0" + d for f, d in frames)
    head = b""
    if body:
        n = len(body)
        head = b"ID3\x03\0\0" + bytes((n >> s) & 0x7F for s in (21, 14, 7, 0)) + body
    path.write_bytes(head + raw.read_bytes())
    raw.unlink()
    return path


def _with_art(path: Path, codec: str) -> Path:
    """ffmpeg 가 그림 트랙으로 써 주는 형식(m4a·flac)"""
    front, back = path.parent / "front.png", path.parent / "back.png"
    front.write_bytes(_img(GREEN))
    back.write_bytes(_img(RED))
    _ff("-f", "lavfi", "-i", "sine=d=2", "-i", back, "-i", front, "-map", "0", "-map", "1", "-map", "2",
        "-c:a", codec, "-c:v", "copy", "-disposition:v", "attached_pic",
        "-metadata:s:v:0", "comment=Cover (back)", "-metadata:s:v:1", "comment=Cover (front)",
        "-metadata", f"title={TAGS[0]}", "-metadata", f"artist={TAGS[1]}", "-metadata", f"album={TAGS[2]}", path)
    return path


def _ogg(path: Path, codec: str) -> Path:
    def block(kind: int, data: bytes) -> str:
        mime = b"image/png"
        return base64.b64encode(struct.pack(">II", kind, len(mime)) + mime
                                + struct.pack(">IIIIII", 0, 300, 300, 24, 0, len(data)) + data).decode()

    _ff("-f", "lavfi", "-i", "sine=d=2", "-c:a", codec, "-ac", "2", "-strict", "-2",
        "-metadata:s:a:0", f"METADATA_BLOCK_PICTURE={block(3, _img(GREEN))}",
        "-metadata:s:a:0", f"title={TAGS[0]}", "-metadata:s:a:0", f"artist={TAGS[1]}",
        "-metadata:s:a:0", f"album={TAGS[2]}", path)
    return path


def _rgb(img: QImage, x=None, y=None) -> tuple[int, int, int]:
    c = img.pixelColor(img.width() // 2 if x is None else x, img.height() // 2 if y is None else y)
    return c.red(), c.green(), c.blue()


def _near(rgb, hexa: str, tol: int = 40) -> bool:
    c = QColor(hexa)
    return all(abs(a - b) <= tol for a, b in zip(rgb, (c.red(), c.green(), c.blue())))


def _make(kind: str, d: Path) -> Path:
    if kind == "mp3":
        return _mp3(d / "a.mp3", [_apic(_img(RED), 4), _apic(_img(GREEN), 3), _text("TIT2", TAGS[0]),
                                  _text("TPE1", TAGS[1]), _text("TALB", TAGS[2])])
    if kind in ("m4a", "flac"):
        return _with_art(d / f"a.{kind}", "aac" if kind == "m4a" else "flac")
    return _ogg(d / f"a.{kind}", "vorbis" if kind == "ogg" else "libopus")


@pytest.mark.parametrize("kind", ["mp3", "m4a", "flac", "ogg", "opus"])
def test_read_art_and_tags(app, tmp_path, kind):
    info = C.read(_make(kind, tmp_path))
    assert info and info.image is not None and info.image.width() == 300
    if kind != "m4a":       # covr 에는 앞표지 표시가 없어 첫 장
        assert _near(_rgb(info.image), GREEN)
    assert (info.title, info.artist, info.album) == TAGS
    assert abs(info.duration - 2.0) < 0.2


@pytest.mark.parametrize("fmt,mime", [("JPEG", "image/jpeg"), ("WEBP", "image/webp")])
def test_jpg_webp(app, tmp_path, fmt, mime):
    info = C.read(_mp3(tmp_path / "a.mp3", [_apic(_img(BLUE, fmt), mime=mime)]))
    assert info.image is not None and _near(_rgb(info.image), BLUE)


def test_cp949_and_latin1_tags(app, tmp_path):
    info = C.read(_mp3(tmp_path / "a.mp3", [_text("TIT2", "바람이 분다", "cp949"), _text("TPE1", "Beyoncé", "latin-1")]))
    assert info.title == "바람이 분다" and info.artist == "Beyoncé" and info.image is None
    for s in ("Motörhead", "déjà vu", "Sigur Rós", "Für Elise", "夜に駆ける", ""):
        assert C.fix_text(s) == s


def test_huge_broken_empty(app, tmp_path):
    big = C.read(_mp3(tmp_path / "big.mp3", [_apic(_img(BLUE, "JPEG", 8000, 8000), mime="image/jpeg")]))
    assert big.image is not None and big.image.size().toTuple() == (C.MAX_SIDE, C.MAX_SIDE)
    bad = C.read(_mp3(tmp_path / "bad.mp3", [_apic(b"\x89PNG\r\n\x1a\nbroken" * 8), _text("TIT2", "제목")]))
    assert bad is not None and bad.image is None and bad.title == "제목"
    cut = tmp_path / "cut.mp3"
    cut.write_bytes(b"ID3\x03\0\0\x7f\x7f\x7f\x7fAPIC\xff\xff\xff\xff")
    empty = tmp_path / "empty.mp3"
    empty.write_bytes(b"")
    for p in (cut, empty, tmp_path / "missing.mp3"):
        info = C.read(p)
        assert info is None or info.image is None
        assert C.thumb(p, 256) is None


def test_no_art_and_folder_cover_ignored(app, tmp_path):
    (tmp_path / "cover.jpg").write_bytes(_img(RED, "JPEG"))
    (tmp_path / "folder.jpg").write_bytes(_img(RED, "JPEG"))
    info = C.read(_mp3(tmp_path / "cover.mp3"))
    assert info is not None and info.image is None


def test_layout(app):
    def info(w, h, artist="a"):
        return C.Info(QImage(w, h, QImage.Format_RGB32), "t", artist)

    for cell in (QRectF(0, 0, 900, 600), QRectF(0, 0, 200, 120)):
        assert C.layout(cell, None) == W.layout(cell) == C.layout(cell, C.Info())
    cells = [(900, 600), (1600, 600), (400, 900), (500, 400), (640, 300), (1200, 220), (300, 340), (260, 180), (120, 90)]
    for cw, ch in cells:
        for aw, ah in ((600, 600), (1600, 400), (400, 1200), (40, 40)):
            cell = QRectF(10, 20, cw, ch)
            at = C.layout(cell, info(aw, ah))
            art = at["art"]
            assert art.width() > 0 and cell.contains(art), (cw, ch, aw, ah)
            assert art.width() <= aw * 2 + 1e-6 and art.height() <= ah * 2 + 1e-6
            assert abs(art.width() / art.height() - aw / ah) < 1e-6
            parts = [at[k] for k in ("art", "wave", "name", "sub", "info") if k in at and at[k].height() > 0]
            for i, a in enumerate(parts):
                assert cell.contains(a), (cw, ch, aw, ah, a)
                assert not any(a.intersects(b) for b in parts[i + 1:]), (cw, ch, aw, ah)
    wide = C.layout(QRectF(0, 0, 1600, 600), info(600, 600))
    assert wide["art"].right() < wide["wave"].left()
    tall = C.layout(QRectF(0, 0, 500, 900), info(600, 600))
    assert tall["art"].bottom() < tall["wave"].top()
    assert tall["info"].bottom() <= 900 - 88       # 아래 가운데 재생·음량 표시 자리
    assert "wave" not in C.layout(QRectF(0, 0, 200, 150), info(600, 600))


def test_thumbnail_cache_and_refresh(app, tmp_path, monkeypatch):
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "cache"))
    p = _mp3(tmp_path / "a.mp3", [_apic(_img(GREEN, w=600, h=600))])
    assert W.load(p) is not None                   # 옛 캐시(파형)가 있어도
    mgr = thumbs.ThumbManager()

    def pm(path):
        req = thumbs.req_for(path, "audio")
        mgr.want("t", [req])
        end = time.time() + 20
        while time.time() < end and mgr.pixmap(req.key) is None:
            app.processEvents()
            time.sleep(0.01)
        return mgr.pixmap(req.key).toImage(), mgr.durations.get(req.key)

    try:
        img, dur = pm(p)                           # 그림이 나온다
        assert _near(_rgb(img), GREEN) and img.width() == thumbs.SIZE and abs(dur - 2.0) < 0.2
        _mp3(p, [_apic(_img(BLUE, w=601, h=601))])  # 파일이 바뀌면 새 그림
        os.utime(p, (time.time() + 5, time.time() + 5))
        assert _near(_rgb(pm(p)[0]), BLUE)
        _mp3(p)                                    # 그림을 빼면 파형
        os.utime(p, (time.time() + 10, time.time() + 10))
        img, dur = pm(p)
        assert img.size().toTuple() == (256, 192) and abs(dur - 2.0) < 0.2
    finally:
        mgr.shutdown()
    art = _mp3(tmp_path / "b.mp3", [_apic(_img(RED))])
    none = _mp3(tmp_path / "c.mp3")
    assert C.thumb(art, 256) and C.thumb(none, 256) is None
    monkeypatch.setattr(C, "read", lambda *a: pytest.fail("캐시가 있는데 다시 읽음"))
    assert C.thumb(art, 256) and C.thumb(none, 256) is None


def _wait(cond, app=None, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if app:
            app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_playback_same_as_without_art(app, tmp_path):
    """길이·프레임 수·끝·반복이 그림 없는 파일과 같고, 그림은 영상으로 잡히지 않는다(폴더의 cover.jpg 도)."""
    (tmp_path / "cover.jpg").write_bytes(_img(RED, "JPEG"))
    seen = []
    for p in (_mp3(tmp_path / "art.mp3", [_apic(_img(GREEN))], 1.0), _mp3(tmp_path / "plain.mp3", sec=1.0)):
        pl = Player(headless=True)
        try:
            pl.load(p)
            assert _wait(lambda: pl.duration > 0 and pl.tracks("audio"))
            assert pl.size == (0, 0) and not pl.has_media and pl.audio_only and pl.seekable
            pl.play()
            assert _wait(lambda: pl.eof), p
            end = (round(pl.duration, 2), pl.frame_count, round(pl.time_pos, 1))
            pl.seek(0.0)
            pl.set_loop(True)
            pl.play()
            last, wrapped = 0.0, False
            t0 = time.time()
            while time.time() - t0 < 5 and not wrapped:
                wrapped = pl.time_pos < last - 0.5
                last = pl.time_pos
                time.sleep(0.02)
            assert wrapped and not pl.eof
            seen.append(end)
        finally:
            pl.free()
    assert seen[0] == seen[1]


def test_video_with_attached_picture_still_video(app, tmp_path):
    (tmp_path / "t.png").write_bytes(_img(RED, w=100, h=100))
    v = tmp_path / "v.mp4"
    _ff("-f", "lavfi", "-i", "testsrc=s=320x240:d=1", "-i", tmp_path / "t.png", "-map", "0", "-map", "1",
        "-c:v:0", "mpeg4", "-c:v:1", "copy", "-disposition:v:1", "attached_pic", v)
    pl = Player(headless=True)
    try:
        pl.load(v)
        assert _wait(lambda: pl.duration > 0)
        assert not pl.audio_only
    finally:
        pl.free()


@pytest.fixture
def rig(app):
    """GL 없이: 캔버스의 칸에 headless 재생기를 넣고 표시층(overlay)만 그린다."""
    c = Canvas()
    c.resize(1200, 700)
    ov = SlotOverlay(c, SimpleNamespace(offsets=[0, 0, 0, 0]))
    ov.setGeometry(0, 0, 1200, 700)
    ov.show_labels = False
    players = []

    def put(slot, path):
        pl = Player(headless=True)
        players.append(pl)
        c._slots[slot] = _Slot(pl)
        pl.load(path)
        return pl

    yield c, ov, put
    ov.waves.shutdown()
    c._slots = [None] * len(c._slots)
    for pl in players:
        pl.free()


def test_viewer_draws_art_wave_hit_and_compare(app, tmp_path, rig):
    c, ov, put = rig
    art = _mp3(tmp_path / "art.mp3", [_apic(_img(GREEN, w=400, h=400))], 4.0)
    plain = _mp3(tmp_path / "plain.mp3", sec=4.0)

    def ready(path):
        return ov.waves.cover(path) is not None and ov.waves.get(path) is not None

    def pixel(at):
        shot = ov.grab().toImage()
        k, pt = shot.devicePixelRatio(), at["art"].center()
        return _rgb(shot, int(pt.x() * k), int(pt.y() * k))

    a = put(0, art)
    assert _wait(lambda: ready(art) and a.duration > 0 and a.tracks("audio"), app)
    cells = dict(ov.audio_cells())
    at = C.layout(cells[0], ov.waves.cover(art))
    assert _near(pixel(at), GREEN)
    r = at["wave"]
    hit = ov.wave_hit(QPointF(r.left() + r.width() * 0.5, r.center().y()))
    assert hit == (0, r) and ov.wave_hit(at["art"].center()) is None

    b = put(1, plain)
    assert _wait(lambda: ready(plain) and b.duration > 0 and b.tracks("audio"), app)
    for mode in ("side", "stack", "wipe", "diff"):
        c.set_layout(mode)
        cells = dict(ov.audio_cells())
        assert 0 in cells, mode
        assert set(cells) == ({0} if mode == "diff" else {0, 1})
        at = C.layout(cells[0], ov.waves.cover(art))
        assert cells[0].contains(at["art"]) and _near(pixel(at), GREEN), mode
        if 1 in cells:                                      # 그림 없는 칸은 지금과 같은 배치
            assert ov.audio_layout(1, cells[1]) == W.layout(cells[1])
