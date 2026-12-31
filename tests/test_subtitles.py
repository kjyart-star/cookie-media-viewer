"""자막: 이름 맞추기·인코딩·SMI·읽기/쓰기·기억, headless mpv 로 자동 붙이기·시간 맞추기·켜고 끄기."""
import os
import shutil
import subprocess
import time
import unicodedata
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
import pytest

from oneview import subtitles as S

SRT = "1\n00:00:00,500 --> 00:00:02,000\n{a}\n\n2\n00:00:03,000 --> 00:00:04,000\n<i>{b}</i>\n\n"
TEXTS = {
    "cp949": ("안녕하세요 만나서 반갑습니다", "이제 집에 가자 그리고 다시는 오지 마"),
    "cp932": ("こんにちは、はじめまして", "これは日本語の字幕ですよ"),
    "gb18030": ("你好，我们是一个中国人", "这个是什么？我不会说"),
    "cp950": ("你好，我們是一個臺灣人", "這個是什麼？我不會說"),
}


@pytest.fixture(autouse=True)
def _prefs(tmp_path, monkeypatch):
    monkeypatch.setenv("ONEVIEW_CACHE_DIR", str(tmp_path / "cache"))
    old = dict(S.PREFS)
    S.PREFS.update(S.DEFAULTS, lang="ko")
    S.DELAYS.clear()
    yield
    S.PREFS.update(old)
    S.DELAYS.clear()


def _touch(folder: Path, *names):
    for n in names:
        p = folder / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"")


# ---------------- 이름 맞추기 ----------------
@pytest.mark.parametrize("sub,lang", [
    ("영상.srt", ""), ("영상.ko.srt", "ko"), ("영상_ko.ass", "ko"), ("영상.kor.smi", "ko"), ("영상.en.forced.vtt", "en"),
    ("영상 (chs).ssa", "zh"), ("영상.JPN.sub", "ja"), ("영상.ko-KR.srt", "ko"), ("영상2.srt", None), ("영상 - 2부.srt", None),
    ("다른.srt", None),
])
def test_match(sub, lang):
    assert S.match_lang("영상", Path(sub).stem) == lang


def test_find_order_and_folders(tmp_path):
    v = tmp_path / "영상.mp4"
    _touch(tmp_path, "영상.mp4", "영상.en.srt", "영상.srt", "영상.ko.srt", "영상.txt", "._영상.srt", "영상10.srt",
           "Subs/영상.ja.ass", "Subtitles/영상.vtt", "자막/Korean.smi", "Subs/2_English.srt", "기타/영상.srt")
    got = [(p.relative_to(tmp_path).as_posix(), lg) for p, lg in S.find_external(v, "ko")]
    assert got[:2] == [("영상.ko.srt", "ko"), ("자막/Korean.smi", "ko")]
    assert got[2] == ("영상.srt", "")
    assert {n for n, _ in got[3:]} == {"영상.en.srt", "Subs/영상.ja.ass", "Subtitles/영상.vtt", "Subs/2_English.srt",
                                       "Subtitles/영상.vtt"}
    assert [n for n, _ in S.find_external(v, "en") and [(p.name, x) for p, x in S.find_external(v, "en")]][0] == "영상.en.srt"


def test_language_only_names_need_single_video(tmp_path):
    _touch(tmp_path, "a.mp4", "b.mp4", "Subs/Korean.srt", "Subs/a.srt")
    assert [p.name for p, _ in S.find_external(tmp_path / "a.mp4", "ko")] == ["a.srt"]


def test_nfd_names(tmp_path):
    nfd = lambda s: unicodedata.normalize("NFD", s)  # noqa: E731
    _touch(tmp_path, "영화.mp4", nfd("영화.ko.srt"))
    got = S.find_external(tmp_path / "영화.mp4", "ko")
    assert len(got) == 1 and got[0][0].exists() and got[0][1] == "ko"
    assert S.match_lang(nfd("영화"), "영화.ko") == "ko"


def test_vobsub_uses_idx(tmp_path):
    _touch(tmp_path, "v.mp4", "v.idx", "v.sub")
    assert [p.name for p, _ in S.find_external(tmp_path / "v.mp4")] == ["v.idx"]


# ---------------- 인코딩·SMI·읽기 ----------------
@pytest.mark.parametrize("enc", [*TEXTS, "utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be"])
def test_encodings(tmp_path, enc):
    a, b = TEXTS.get(enc, TEXTS["cp949"])
    src = tmp_path / "v.srt"
    raw = SRT.format(a=a, b=b).replace("\n", "\r\n").encode(enc)
    src.write_bytes(raw)
    assert S.read_cues(src) == [(0.5, 2.0, a), (3.0, 4.0, b)]
    f = S.prepare(src)[0][0]
    assert Path(f).read_bytes().decode("utf-8").count(a) == 1
    assert src.read_bytes() == raw                                  # 원본은 그대로
    assert (f == str(src)) == (enc == "utf-8")


SMI = """<SAMI><HEAD><STYLE TYPE="text/css"><!-- .KRCC {Name:Korean;} .ENCC {Name:English;} --></STYLE></HEAD><BODY>
<SYNC Start=500><P Class=KRCC>첫 줄<br>둘째 줄
<SYNC Start=500><P Class=ENCC>first &amp; line
<SYNC Start=2000><P Class=KRCC>&nbsp;
<SYNC Start=3000><P Class=KRCC><font color="red">끝</font>
</BODY></SAMI>"""


def test_smi(tmp_path):
    src = tmp_path / "v.smi"
    src.write_bytes(SMI.encode("cp949"))
    assert S.read_cues(src, "ko") == [(0.5, 2.0, "첫 줄\n둘째 줄"), (3.0, 7.0, "끝")]
    assert S.read_cues(src, "en") == [(0.5, 4.5, "first & line")]
    ko = S.prepare(src, "", "ko")
    assert [x[2] for x in ko] == ["ko", "en"] and all(x[0].endswith(".srt") for x in ko)
    assert S.prepare(src, "", "en")[0][2] == "en"
    assert S.read_cues(ko[0][0]) == S.read_cues(src, "ko")


def test_read_ass_microdvd_vtt_and_write(tmp_path):
    a = tmp_path / "v.ass"
    a.write_text("[Events]\nDialogue: 0,0:00:01.50,0:00:02.00,Default,,0,0,0,,{\\b1}가, 나\\N다\n", encoding="utf-8")
    assert S.read_cues(a) == [(1.5, 2.0, "가, 나\n다")]
    d = tmp_path / "v.sub"
    d.write_text("{1}{1}25\n{25}{50}hello|world\n", encoding="utf-8")
    assert S.read_cues(d) == [(1.0, 2.0, "hello\nworld")]
    v = tmp_path / "v.vtt"
    v.write_text("WEBVTT\n\n00:01.000 --> 00:02.000 align:center\nhi\n", encoding="utf-8")
    assert S.read_cues(v) == [(1.0, 2.0, "hi")]
    out = S.write_srt([(3661.25, 3662.0, "a\nb")], tmp_path / "o.srt")
    assert "01:01:01,250 --> 01:01:02,000" in out.read_text(encoding="utf-8")
    assert S.read_cues(out) == [(3661.25, 3662.0, "a\nb")]


def test_broken(tmp_path):
    for n, data in (("a.srt", b"\x00\xff\x13garbage"), ("b.smi", b"<sami><sync start=x>"), ("c.sub", os.urandom(64)), ("d.ass", b"")):
        p = tmp_path / n
        p.write_bytes(data)
        S.read_cues(p)
        assert S.prepare(p)
    assert S.read_cues(tmp_path / "없음.srt") == []


# ---------------- 기억 ----------------
def test_prefs_roundtrip(tmp_path):
    from PySide6.QtCore import QSettings
    cfg = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    S.PREFS.update(on=False, scale=1.4, pos=80)
    S.set_delay(tmp_path / "v.mp4", 0.30000000001)
    S.save_prefs(cfg)
    cfg.sync()
    S.PREFS.update(S.DEFAULTS)
    S.DELAYS.clear()
    S.load_prefs(QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    assert (S.PREFS["on"], S.PREFS["scale"], S.PREFS["pos"]) == (False, 1.4, 80)
    assert S.delay_for(tmp_path / "v.mp4") == 0.3
    S.set_delay(tmp_path / "v.mp4", 0)
    assert not S.DELAYS


# ---------------- headless mpv ----------------
def _wait(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def media(tmp_path):
    pytest.importorskip("mpv")
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg 없음")
    v = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=gray:size=320x180:rate=24:duration=6",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(v)], check=True)
    (tmp_path / "clip.ko.srt").write_bytes(SRT.format(a="하나", b="둘이다 그리고").encode("cp949"))
    (tmp_path / "clip.en.srt").write_text(SRT.format(a="one", b="two"), encoding="utf-8")
    shutil.copy(v, tmp_path / "bare.mp4")
    return tmp_path


@pytest.fixture
def player():
    from oneview.player import Player
    p = Player(headless=True)
    yield p
    p.free()


def _text(p, t):
    p.seek(t)
    assert _wait(lambda: abs(p.time_pos - t) < 0.06)
    time.sleep(0.2)
    return p._mpv.sub_text or ""


def test_auto_attach_delay_and_memory(media, player):
    p, v = player, media / "clip.mp4"
    p.load(v)
    assert _wait(lambda: len(p.tracks("sub")) == 2 and not p.subs.busy)
    assert [(t["lang"], t["selected"]) for t in p.tracks("sub")] == [("ko", True), ("en", False)]
    assert _text(p, 1.0) == "하나"
    S.set_delay(v, 1.0)
    p.apply_sub_prefs()
    assert _text(p, 1.0) == ""                       # 0.5~2.0초 글이 1.5~3.0초에 나온다
    assert _text(p, 2.5) == "하나"
    p.load(media / "bare.mp4")                       # 다른 영상에는 시간 맞추기도 자막도 안 남는다
    assert _wait(lambda: p.duration > 0)
    time.sleep(0.3)
    assert p.tracks("sub") == [] and float(p._mpv.sub_delay) == 0.0
    p.load(v)                                        # 다시 열면 그 파일 값이 돌아온다
    assert _wait(lambda: len(p.tracks("sub")) == 2)
    assert float(p._mpv.sub_delay) == 1.0


def test_on_off_and_style(media):
    from oneview.player import Player
    S.PREFS.update(on=False, scale=1.3, pos=90)
    p = Player(headless=True)
    try:
        p.load(media / "clip.mp4")
        assert _wait(lambda: any(t["selected"] for t in p.tracks("sub")))
        assert p._mpv.sub_visibility is False and not p.sub_shown
        assert (round(float(p._mpv.sub_scale), 2), float(p._mpv.sub_pos)) == (1.3, 90.0)
        S.PREFS["on"] = True
        p.apply_sub_prefs()
        assert _wait(lambda: p._mpv.sub_visibility is True) and p.sub_shown
    finally:
        p.free()


def test_manual_add_and_fast_switch(media, player):
    p = player
    extra = media / "other name.smi"
    extra.write_bytes(SMI.encode("cp949"))
    p.load(media / "bare.mp4")
    p.add_subtitle(extra)                            # 열리는 중에 놓아도 붙는다
    assert _wait(lambda: len(p.tracks("sub")) == 2 and not p.subs.busy)
    assert _text(p, 1.0) == "첫 줄\n둘째 줄"
    p.add_subtitle(extra)                            # 같은 파일은 두 번 붙지 않는다
    assert _wait(lambda: not p.subs.busy)
    time.sleep(0.2)
    assert len(p.tracks("sub")) == 2
    p.load(media / "clip.mp4")                       # 연 직후 바로 다른 것으로: 옛 자막이 새 파일에 붙지 않는다
    p.load(media / "bare.mp4")
    assert _wait(lambda: p.duration > 0 and not p.subs.busy)
    time.sleep(0.3)
    assert p.tracks("sub") == []


def test_broken_subtitle_keeps_playing(media, player):
    (media / "bare.srt").write_bytes(os.urandom(200))
    player.load(media / "bare.mp4")
    assert _wait(lambda: player.duration > 0 and not player.subs.busy)
    assert not player.failed
    assert _text(player, 1.0) == ""


def _chosen(p):
    """(주 자막 파일 내용 첫 글, 보조 자막이 있는지)"""
    tl = p._mpv.track_list
    sid = [t for t in tl if t["type"] == "sub" and t.get("selected") and not p.sub_second]
    return Path(sid[0]["external-filename"]).read_text(encoding="utf-8") if sid else ""


def test_dropped_subtitle_beats_auto(media, player):
    """영상을 연 직후(함께) 놓은 자막은 자동 찾기가 늦게 끝나도 골라진 채로 남는다"""
    p = player
    extra = media / "other name.smi"
    extra.write_bytes(SMI.encode("cp949"))
    for i in range(20):
        drop, word = (extra, "첫 줄") if i % 2 == 0 else (media / "clip.en.srt", "one")   # 자동이 찾는 파일을 놓아도 같다
        p.load(media / "bare.mp4")
        p.load(media / "clip.mp4")
        p.add_subtitle(drop)
        assert _wait(lambda: not p.subs.busy and len(p.tracks("sub")) == (4 if drop == extra else 2))     # SMI 는 언어 두 개
        time.sleep(0.15)
        assert word in _chosen(p), i
    p.load(media / "bare.mp4")                       # 다른 파일에서는 다시 자동으로 고른다
    p.load(media / "clip.mp4")
    assert _wait(lambda: not p.subs.busy and len(p.tracks("sub")) == 2)
    time.sleep(0.15)
    assert "하나" in _chosen(p)
    p.add_subtitle(extra)                            # 자동이 고른 뒤에 놓아도 놓은 것이 이긴다
    assert _wait(lambda: not p.subs.busy and len(p.tracks("sub")) == 4)
    time.sleep(0.15)
    assert "첫 줄" in _chosen(p)


def test_pair_right_after_open_beats_auto(media, player):
    """연 직후 정한 주·보조 자막을 자동 찾기가 바꾸지 않는다"""
    p = player
    for i in range(10):
        p.load(media / "bare.mp4")
        p.load(media / "clip.mp4")
        p.set_sub_tracks(media / "clip.en.srt", media / "clip.ko.srt")
        assert _wait(lambda: not p.subs.busy and len(p.tracks("sub")) == 2)
        time.sleep(0.15)
        by = {t["id"]: Path(t["external-filename"]).read_text(encoding="utf-8") for t in p._mpv.track_list if t["type"] == "sub"}
        assert "one" in by.get(p._mpv.sid, "") and "하나" in by.get(p._mpv.secondary_sid, ""), (i, by)
