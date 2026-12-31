"""오디오 파형: 오디오 판정, 만들기(무음·아주 짧은 파일·한글 경로), 위치↔x 환산, 탐색 화면 썸네일."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CMV_TEST_HIDE", "1")
import math
import struct
import time
import wave
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QRectF
from PySide6.QtWidgets import QApplication

from oneview.player import Player
from oneview.ui import thumbs
from oneview.ui import waveform as W


def _wav(path: Path, sec: float, amp: float, rate: int = 8000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(b"".join(struct.pack("<h", int(amp * 32000 * math.sin(i / 3))) for i in range(int(sec * rate))))
    return path


def _audio_only(source, size=(0, 0), tracks=None):
    fake = SimpleNamespace(source=source, size=size, m=SimpleNamespace(track_list=tracks))
    return Player.audio_only.fget(fake)


def test_audio_only_detection():
    a, v = {"type": "audio"}, {"type": "video"}
    assert _audio_only(Path("x.mp3"))                              # 트랙 목록이 오기 전: 확장자
    assert not _audio_only(Path("x.mp4"))
    assert _audio_only(Path("x.mp4"), tracks=[a])                  # 소리만 든 영상 파일
    assert not _audio_only(Path("x.mp3"), tracks=[a, v])           # 진짜 영상 트랙
    assert _audio_only(Path("x.mp3"), tracks=[a, {**v, "albumart": True}])   # 앨범 그림은 영상이 아님(표시층이 그린다)
    assert not _audio_only(Path("x.mp3"), size=(500, 500))
    assert not _audio_only(None)


def test_generate_tone_silence_short_korean_path(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "cache"))
    tone = W.load(_wav(tmp_path / "한글 폴더" / "효과음.wav", 2.0, 0.8))
    assert tone and len(tone.peaks) == W.PIC_W and max(tone.peaks) > 150
    assert abs(tone.duration - 2.0) < 0.1 and tone.rate == 8000 and tone.channels == 1
    silent = W.generate(_wav(tmp_path / "silent.wav", 1.0, 0.0))
    assert silent and len(silent.peaks) == W.PIC_W and max(silent.peaks) <= 3
    short = W.generate(_wav(tmp_path / "short.wav", 0.02, 0.8))
    assert short and max(short.peaks) > 0
    bad = tmp_path / "bad.mp3"
    bad.write_bytes(b"not audio")
    assert W.generate(bad) is None


def test_cache_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "cache"))
    p = _wav(tmp_path / "a.wav", 0.5, 0.5)
    w = W.load(p)
    assert W.cache_read(p) == w


def test_position_to_x():
    r = QRectF(100, 0, 400, 50)
    assert W.pos_to_x(0, 10, r) == 100 and W.pos_to_x(5, 10, r) == 300 and W.pos_to_x(99, 10, r) == 500
    assert W.pos_to_x(3, 0, r) == 100
    assert W.x_to_frac(300, r) == 0.5 and W.x_to_frac(0, r) == 0.0 and W.x_to_frac(900, r) == 1.0
    assert "wave" not in W.layout(QRectF(0, 0, 200, 120))
    at = W.layout(QRectF(0, 0, 900, 600))
    assert at["icon"].bottom() < at["wave"].top() < at["wave"].bottom() < at["name"].top() < at["info"].top()
    assert at["info"].bottom() <= 600


def test_browser_audio_thumbnail_key(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEVIEW_THUMB_DIR", str(tmp_path / "cache"))
    app = QApplication.instance() or QApplication([])
    a = thumbs.req_for(_wav(tmp_path / "a.wav", 1.0, 0.8), "audio")
    b = thumbs.req_for(_wav(tmp_path / "b.wav", 3.0, 0.0), "audio")
    assert a.mpv and a.key[0].endswith("a.wav") and a.key != b.key
    mgr = thumbs.ThumbManager()
    try:
        mgr.want("t", [a, b])
        end = time.time() + 20
        while time.time() < end and not (mgr.pixmap(a.key) and mgr.pixmap(b.key)):
            app.processEvents()
            time.sleep(0.01)
        assert abs(mgr.durations[a.key] - 1.0) < 0.1 and abs(mgr.durations[b.key] - 3.0) < 0.1
        assert mgr.pixmap(a.key).toImage() != mgr.pixmap(b.key).toImage()
    finally:
        mgr.shutdown()
