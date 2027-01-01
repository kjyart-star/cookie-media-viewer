"""앨범 그림: 형식별 읽기·태그(CP949 로 잘못 적힌 ID3 포함)·깨진 파일, 배치, 썸네일 캐시, 재생 끝·반복, 뷰어 화면 픽셀.
파일은 ffmpeg 로 만든 소리에 직접 만든 단색 그림을 넣는다."""
import base64
import os
import shutil
import struct
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
import pytest
from PySide6.QtCore import QBuffer, QByteArray, QEvent, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent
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
            assert "wave" not in at and abs(art.center().x() - cell.center().x()) < 1e-6
            assert art.width() <= aw * 2 + 1e-6 and art.height() <= ah * 2 + 1e-6
            assert abs(art.width() / art.height() - aw / ah) < 1e-6
            parts = [at[k] for k in ("art", "name", "sub", "info") if k in at and at[k].height() > 0]
            for i, a in enumerate(parts):
                assert cell.contains(a), (cw, ch, aw, ah, a)
                assert not any(a.intersects(b) for b in parts[i + 1:]), (cw, ch, aw, ah)
    wide = C.layout(QRectF(0, 0, 1600, 600), info(600, 600))
    assert wide["art"].bottom() < wide["name"].top() and wide["art"].height() > 380     # 파형 자리까지 그림이 쓴다
    tall = C.layout(QRectF(0, 0, 500, 900), info(600, 600))
    assert tall["art"].bottom() < tall["name"].top()
    assert tall["info"].bottom() <= 900 - 88       # 아래 가운데 재생·음량 표시 자리
    assert set(C.layout(QRectF(0, 0, 200, 150), info(600, 600))) == {"art"}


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


def _pixel(ov, pt):
    shot = ov.grab().toImage()
    k = shot.devicePixelRatio()
    return _rgb(shot, int(pt.x() * k), int(pt.y() * k))


def _press(c, pos):
    """캔버스를 눌렀을 때 잡히는 끌기 종류"""
    c.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, pos, c.mapToGlobal(pos), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    kind = c._drag and c._drag[0]
    c._drag = None
    return kind


def test_viewer_art_has_no_wave_and_compare(app, tmp_path, rig, monkeypatch):
    c, ov, put = rig
    art = _mp3(tmp_path / "art.mp3", [_apic(_img(GREEN, w=400, h=400))], 4.0)
    plain = _mp3(tmp_path / "plain.mp3", sec=4.0)
    asked, real = [], ov.waves.get
    monkeypatch.setattr(ov.waves, "get", lambda p: asked.append(p) or real(p))
    c.wave_hit, sought = ov.wave_hit, []
    c.wave_seek = lambda *a: sought.append(a)

    a = put(0, art)
    assert _wait(lambda: ov.waves.cover(art) is not None and a.duration > 0 and a.tracks("audio"), app)
    info = ov.waves.cover(art)
    assert (info.codec, info.rate, info.channels) == ("mp3", 44100, 1)
    cells = dict(ov.audio_cells())
    at = ov.audio_layout(0, cells[0])
    assert "wave" not in at and _near(_pixel(ov, at["art"].center()), GREEN)
    old = W.layout(cells[0])["wave"]                          # 파형이 있던 자리
    for x in (0.05, 0.5, 0.95):
        p = QPointF(old.left() + old.width() * x, old.center().y())
        assert ov.wave_hit(p) is None and _press(c, p) == _press(c, QPointF(4, 4))
    assert not sought and ov.wave_positions()[0][1] == 0
    assert asked == [] and ov.waves._thread is None           # 파형 계산을 시작하지 않음

    b = put(1, plain)
    assert _wait(lambda: ov.waves.cover(plain) is not None and real(plain) is not None and b.duration > 0
                 and b.tracks("audio"), app)
    for mode in ("side", "stack", "wipe", "diff", "quad"):
        c.set_layout(mode)
        cells = dict(ov.audio_cells())
        assert set(cells) == ({0} if mode == "diff" else {0, 1}), mode
        at = ov.audio_layout(0, cells[0])
        assert cells[0].contains(at["art"]) and _near(_pixel(ov, at["art"].center()), GREEN), mode
        if 1 in cells:                                      # 그림 없는 칸은 파형 그대로
            assert ov.audio_layout(1, cells[1]) == W.layout(cells[1])
            r = W.layout(cells[1])["wave"]
            assert ov.wave_hit(r.center()) == (1, r)
    assert art not in asked and plain in asked
    c.set_layout("single")
    for size in ((1200, 700), (300, 200), (160, 110)):
        c.resize(*size)
        ov.setGeometry(0, 0, *size)
        cells = dict(ov.audio_cells())
        at = ov.audio_layout(0, cells[0])
        assert all(cells[0].contains(r) for r in at.values() if r.height() > 0), size
        assert _near(_pixel(ov, at["art"].center()), GREEN), size


@pytest.mark.parametrize("has_art", [True, False])
def test_late_art_no_wave_flash(app, tmp_path, rig, monkeypatch, has_art):
    """그림 확인이 늦으면 그 사이에 파형을 계산하지도 그리지도 않는다."""
    c, ov, put = rig
    path = _mp3(tmp_path / "a.mp3", [_apic(_img(GREEN))] if has_art else [], 4.0)
    gate, real = threading.Event(), C.read
    monkeypatch.setattr(C, "read", lambda *a: gate.wait(10) and real(*a))
    asked, get = [], ov.waves.get
    monkeypatch.setattr(ov.waves, "get", lambda p: asked.append(p) or get(p))
    a = put(0, path)
    assert _wait(lambda: a.duration > 0 and a.tracks("audio"), app)
    cell = dict(ov.audio_cells())[0]
    blank = ov.grab().toImage()
    assert ov.audio_layout(0, cell) == {} and ov.wave_hit(W.layout(cell)["wave"].center()) is None
    ov.wave_positions()
    assert asked == [] and blank == ov.grab().toImage()
    empty = QImage(blank.size(), blank.format())
    empty.fill(blank.pixelColor(0, 0))
    assert blank == empty
    gate.set()
    assert _wait(lambda: ov.waves.cover(path) is not None, app)
    assert ov.grab().toImage() != blank
    assert bool(asked) is not has_art


def test_unreadable_is_no_art_not_pending(app, tmp_path, rig):
    _c, ov, _put = rig
    bad = tmp_path / "empty.mp3"
    bad.write_bytes(b"")
    assert _wait(lambda: ov.waves.cover(bad) is not None, app) and ov.waves.cover(bad).image is None
