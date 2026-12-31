"""자막 자동 번역의 화면 쪽: CC 메뉴 항목, 모델 받기 동의·진행 창, 끝난 줄을 자막에 반영, 조용한 진행 표시.
번역·서버·내려받기는 oneview.subtrans. 실행 파일(llama-server)이 없으면 아무것도 보이지 않는다."""
from __future__ import annotations

import os
import shutil
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QProgressBar,
                               QPushButton, QVBoxLayout)

from .. import subtitles, subtrans
from . import actions as AC
from . import windows
from .i18n import tr
from .statuslayout import StatusLabel

POLL_MS = 200
RELOAD_EVERY = 1.5          # 화면 자막을 다시 읽는 가장 짧은 간격(초)
IDLE_STOP = 30.0            # 번역이 끝나고 이만큼 지나면 llama-server 를 끈다

_runs: dict = {}            # player -> Run
_seen: dict = {}            # player -> [load_id, 처음 본 시각, 캐시 조회 결과 또는 None, 끝났는가]
_detected: dict = {}        # 꼬리표 없는 외부 자막 경로 -> 언어(읽는 중이면 None)
_timer: QTimer | None = None
_idle_since: float | None = None
_dialog = None


def available() -> bool:
    return subtrans.find_server() is not None


def auto_on(win) -> bool:
    return str(win.cfg.value("sub_autotrans", False)).lower() in ("true", "1")


class Run:
    def __init__(self, win, player, job: subtrans.Job, user: bool):
        self.win, self.player, self.job, self.user = win, player, job, user
        self.load_id = player.load_id
        self.path: Path | None = None       # mpv 에 붙인 번역 srt
        self.shown = 0                      # 화면에 반영한 job.version
        self.asked_add = False
        self.pair = False                   # 트랙이 붙으면 원문을 보조로 함께 띄운다
        self.last = 0.0
        self.told = False
        self.resumed = ""                   # 이어서 번역: 멈춘 것의 캐시 키(원문이 바뀌었으면 달라진다)

    def alive(self) -> bool:
        return (self.win in windows.all_windows() and self.player in self.win.canvas.players()
                and self.player.load_id == self.load_id and self.player.source is not None)


def setup(win):
    global _timer
    lbl = StatusLabel(steps=((5, None, True),))
    lbl.hide()
    lay = win.statusbar.layout()
    lay.insertWidget(lay.count() - 1, lbl)
    win._trans_label = lbl
    if _timer is None:
        app = QApplication.instance()
        _timer = QTimer(app)
        _timer.timeout.connect(poll)
        _timer.start(POLL_MS)
        app.aboutToQuit.connect(shutdown)


def shutdown():
    for r in _runs.values():
        r.job.stop()
    subtrans.SERVER.stop()


# ---------------- 트랙 ----------------
def _tracks(p) -> list[dict]:
    return [t for t in (p.m._c.get("track-list") or []) if t.get("type") == "sub"]


def _ours(t: dict) -> bool:
    f = t.get("external-filename")
    return bool(f) and Path(f).parent.parent == subtrans.cache_root() / "subtrans"


def track_lang(t: dict) -> str | None:
    """ko/en/ja/zh/other, 모르면 '', 글을 읽어 알아보는 중이면 None"""
    lang = subtrans.tag_lang(t.get("lang"))
    f = t.get("external-filename")
    if lang or not f or t.get("codec") in subtrans.IMAGE_CODECS:
        return lang
    if f not in _detected:
        _detected[f] = None

        def body():
            _detected[f] = subtrans.detect(c[2] for c in subtitles.read_cues(f))

        threading.Thread(target=body, daemon=True).start()
    return _detected[f]


def _primary(t: dict) -> bool:
    return bool(t.get("selected")) and t.get("main-selection") != 1        # 1 = 보조 자막


def _selected(p) -> dict | None:
    return next((t for t in _tracks(p) if _primary(t)), None)


def _origin(t: dict) -> str:
    return t.get("external-filename") or f"ff:{t.get('ff-index')}"


# ---------------- 번역과 원문 함께 보기 ----------------
def both_on(win) -> bool:
    return str(win.cfg.value("sub_trans_both", False)).lower() in ("true", "1")


def set_both(win, on: bool):
    """체크를 바꾼다: 설정에 남아 다음 영상에도. 지금 번역 자막이 떠 있는 영상에는 바로."""
    win.cfg.setValue("sub_trans_both", bool(on))
    for p, r in list(_runs.items()):
        if r.alive():
            apply_both(r, on, user=True)


def apply_both(r, on: bool, user: bool = False) -> bool:
    """on: 번역 = 기본 자막, 원문 = 보조 자막. off: 번역만. 번역 트랙이 아직 없으면 False."""
    from . import submenu

    p = r.player
    tracks = _tracks(p)
    mine = next((t for t in tracks if r.path is not None and t.get("external-filename") == str(r.path)), None)
    if mine is None:
        return False
    others = [t for t in tracks if not _ours(t)]
    src = next((t for t in others if _origin(t) == r.job.origin), None) or next(
        (t for t in others if track_lang(t) == r.job.lang), None)
    if src is None or (not on and not _primary(mine)):
        return True
    second = src["id"] if on else None
    video = p.subs.video
    if on and not subtitles.delay_for(video, True):     # 원문에 맞춰 둔 시간은 보조 자리에서도 같게
        subtitles.set_delay(video, subtitles.delay_for(video), True)
    if user and on:
        submenu.set_tracks(r.win, mine["id"], second, r.win.canvas.players().index(p))     # 누른 것이니 자막도 켠다
    else:
        p.set_sub_tracks(mine["id"], second)
    return True


def can_translate(p) -> bool:
    if p is None or p.subs.video is None:
        return False
    t = _selected(p)
    return t is not None and not _ours(t) and track_lang(t) in ("", "en", "ja", "zh")


# ---------------- 시작·멈춤 ----------------
def _player(win):
    return win.canvas.player(win.canvas.active_slot)


def _run_of(p) -> Run | None:
    r = _runs.get(p)
    return r if r is not None and r.load_id == p.load_id else None


def _stop_others(p):
    for q, r in _runs.items():
        if q is not p:
            r.job.stop()


def translate(win, p=None, track: dict | None = None, user: bool = True):
    p = p or _player(win)
    if p is None or p.subs.video is None:
        return
    track = track or _selected(p)
    if track is None:
        return
    if track.get("codec") in subtrans.IMAGE_CODECS:
        win.say(tr("trans.image"))
        return
    if not subtrans.model_ready():
        if user:
            opened = p.load_id       # 받는 동안 다른 영상을 열었으면 옛 트랙으로 시작하지 않는다
            ask_model(win, lambda: translate(win, p, track, user) if p.load_id == opened else None)
        return
    video, load_id = p.subs.video, p.load_id
    ext = track.get("external-filename")
    job = subtrans.Job(video, tag=track.get("lang") or "")
    if ext:
        lang = subtrans.tag_lang(track.get("lang"))
        job.source = lambda: subtitles.read_cues(ext, lang)
    else:
        ff = track.get("ff-index")
        job.source = lambda: subtrans.extract_embedded(video, ff, job.cancel)
    job.origin = _origin(track)
    old = _run_of(p)
    if old is not None:
        old.job.stop()
    _stop_others(p)
    run = _runs[p] = Run(win, p, job, user)
    if old is not None:
        run.path, run.asked_add = old.path, old.asked_add
    run.load_id = load_id
    job.position = _position(p)
    job.start()
    if user:
        from . import submenu

        submenu.set_on(win, True)


def selected_run(p) -> Run | None:
    """선택한 자막이 지금 붙여 둔 번역 자막이면 그 작업"""
    r = _run_of(p) if p is not None else None
    t = _selected(p) if r is not None else None
    if t is None or r.path is None or t.get("external-filename") != str(r.path):
        return None
    return r


def source_track(p, origin: str) -> dict | None:
    """번역했던 원문 트랙. 파일이 없어졌으면 None"""
    t = next((t for t in _tracks(p) if not _ours(t) and _origin(t) == origin), None)
    if t is None or (t.get("external-filename") and not Path(t["external-filename"]).is_file()):
        return None
    return t


def resume(win):
    """덜 끝난 번역을 남은 줄만. 끝난 줄은 캐시에서 온다(원문이 바뀌었으면 캐시가 안 맞아 처음부터)."""
    p = _player(win)
    old = selected_run(p)
    if old is None:
        return
    track = source_track(p, old.job.origin)
    if track is None:
        win.say(tr("trans.nosource.d"))
        return
    key = old.job.key
    translate(win, p, track)
    new = _run_of(p)
    if new is not old:
        new.resumed = key


def stop(win):
    r = _run_of(_player(win))
    if r is not None:
        r.job.stop()
        win.say(tr("trans.stopped"))


def set_auto(win, on: bool):
    win.cfg.setValue("sub_autotrans", bool(on))
    _seen.clear()
    if on and not subtrans.model_ready():
        ask_model(win, _seen.clear)


# ---------------- 메뉴 ----------------
def add_menu(win, m):
    if not available():
        return
    p = _player(win)
    r = _run_of(p) if p is not None else None
    m.addSeparator()
    if r is not None and r.job.active:
        m.addAction(tr("trans.stop")).triggered.connect(lambda _c=False: stop(win))
    elif (mine := selected_run(p)) is not None and len(mine.job.done) < len(mine.job.cues):
        a = m.addAction(tr("trans.resume", n=len(mine.job.done), total=len(mine.job.cues)))
        found = source_track(p, mine.job.origin) is not None
        a.setEnabled(found)
        a.setToolTip(tr("trans.resume.d" if found else "trans.nosource.d"))
        a.triggered.connect(lambda _c=False: resume(win))
    else:
        a = m.addAction(tr("trans.to_ko"))
        a.setEnabled(can_translate(p))
        a.setToolTip(tr("trans.complete.d" if mine is not None else "trans.to_ko.d"))
        a.triggered.connect(lambda _c=False: translate(win))
    a = m.addAction(tr("trans.auto"))
    a.setCheckable(True)
    a.setChecked(auto_on(win))
    a.setToolTip(tr("trans.auto.d"))
    a.triggered.connect(lambda on: set_auto(win, on))
    a = m.addAction(tr("trans.both"))
    a.setCheckable(True)
    a.setChecked(both_on(win))
    a.setToolTip(tr("trans.both.d"))
    a.triggered.connect(lambda on: set_both(win, on))
    a = m.addAction(tr("trans.save"))
    a.setEnabled(r is not None and bool(r.job.done))
    a.triggered.connect(lambda _c=False: save(win))
    path = subtrans.model_path()
    a = m.addAction(tr("trans.delete"))
    a.setEnabled(path.exists() or path.with_name(path.name + ".part").exists())
    a.triggered.connect(lambda _c=False: delete_model(win))


def save(win):
    p = _player(win)
    r = _run_of(p) if p is not None else None
    if r is None or not r.job.done:
        return
    default = r.job.video.with_name(r.job.video.stem + ".ko.srt")
    f, _ = QFileDialog.getSaveFileName(win, tr("trans.save"), str(default), "SubRip (*.srt)")
    if not f:
        return
    try:
        subtitles.write_srt(r.job.merged(), f)
    except OSError as e:
        win.say(str(e))


def delete_model(win):
    if QMessageBox.question(win, tr("trans.delete"), tr("trans.delete.ask")) != QMessageBox.Yes:
        return
    shutdown()
    subtrans.delete_model()
    win.say(tr("trans.deleted"))


# ---------------- 반영 ----------------
def _position(p) -> float:
    return float(p.m._c.get("time-pos") or 0.0) - subtitles.delay_for(p.subs.video)


def _prune_live(keep: int = 30):
    """mpv 에 주는 srt 는 언제든 다시 만들 수 있으니 최근 것만 둔다"""
    dirs = sorted(subtrans.trans_dir().glob("live-*/"), key=lambda d: d.stat().st_mtime)
    for d in dirs[:-keep]:
        shutil.rmtree(d, ignore_errors=True)


def _reload_secondary(p, tid: int, main: int | None):
    """번역을 보조 자리에 둔 경우: mpv 는 다시 읽은 트랙을 기본 자리에 넣으므로, 다 읽은 뒤 두 자리를 되돌린다"""
    done, load_id = p._mpv.command_async("sub-reload", tid), p.load_id

    def body():
        try:
            done.result(10)
            if p.load_id == load_id:
                new = p._mpv._get_property("sid")
                p.m["sid"] = "no"       # 옵션 값이 옛 번호 그대로라, 먼저 비워야 같은 번호를 다시 고를 수 있다
                p.select_pair(main, new)
        except Exception:  # noqa: BLE001  (그사이 파일이 바뀌었거나 닫힘)
            pass

    threading.Thread(target=body, daemon=True).start()


def publish(r: Run) -> bool:
    """번역한 줄까지 담은 srt 를 다시 쓰고 mpv 가 다시 읽게. 아직 못 했으면 False(다음에)."""
    p, job = r.player, r.job
    if p.subs.busy:
        return False
    # sub-reload 는 sub-add 때 준 제목·언어를 버리고 파일 이름에서 다시 정한다 -> 이름이 곧 트랙 제목
    path = subtrans.trans_dir() / f"live-{job.key[:24]}" / f"{tr('trans.track')}.ko.srt"
    if r.path is not None and r.path.parent == path.parent:
        path = r.path                   # 도중에 화면 언어를 바꿔도 같은 트랙
    track = next((t for t in _tracks(p) if t.get("external-filename") == str(path)), None)
    if track is not None and not track.get("selected"):
        return False                    # 다른 자막을 보는 중이면 건드리지 않는다(다시 고르면 반영)
    main = _selected(p)
    if track is None and r.asked_add and r.path == path:
        return False                    # sub-add 가 아직 반영 전이거나 사용자가 지웠다
    tmp = path.with_name(path.name + ".tmp")
    try:
        if not path.parent.is_dir():
            _prune_live()
            path.parent.mkdir(parents=True, exist_ok=True)
        subtitles.write_srt(job.merged(), tmp)
        os.replace(tmp, path)
    except OSError:
        return False                    # 윈도우: mpv 가 읽는 순간과 겹침
    if track is None:
        r.path, r.asked_add, r.pair = path, True, both_on(r.win)
        p._mpv.command_async("sub-add", str(path), "select", path.name, "ko")
    elif _primary(track):
        p._mpv.command_async("sub-reload", track["id"])       # 기본 자막 다시 읽기는 보조 자막을 그대로 둔다
    else:
        _reload_secondary(p, track["id"], main["id"] if main else None)
    return True


def poll():
    global _idle_since
    now = time.monotonic()
    for w in windows.all_windows():     # 조작 막대의 _tick 은 정지 중에는 안 돌아서 여기서 본다
        sync(w)
    for p, r in list(_runs.items()):
        if not r.alive():
            r.job.stop()
            del _runs[p]
            continue
        job = r.job
        job.position = _position(p)
        if r.resumed and job.key:
            if job.key != r.resumed:
                r.win.say(tr("trans.changed"))
            r.resumed = ""
        if r.pair and not p.subs.busy and apply_both(r, both_on(r.win)):
            r.pair = False
        if job.version != r.shown and (now - r.last >= RELOAD_EVERY or not job.active):
            v = job.version
            if publish(r):
                r.shown, r.last = v, now
        if not job.active and not r.told:
            r.told = True
            if job.state == "error" and (r.user or job.error not in ("lang", "empty")):
                r.win.say(tr({"lang": "trans.lang", "empty": "trans.empty"}.get(job.error, "trans.failed")))
            elif job.state == "done" and r.user:
                r.win.say(tr("trans.done"))
    if any(r.job.active for r in _runs.values()) or not subtrans.SERVER.running:
        _idle_since = None
    elif _idle_since is None:
        _idle_since = now
    elif now - _idle_since > IDLE_STOP:
        subtrans.SERVER.stop()


# ---------------- 창마다(poll 에서) ----------------
def sync(win):
    if not available():
        return
    p = _player(win)
    r = _run_of(p) if p is not None else None
    text = ""
    if r is not None and r.job.active:
        j = r.job
        text = (tr("trans.reading") if j.state == "read" else tr("trans.starting") if j.state == "start"
                else tr("trans.progress", n=len(j.done), total=len(j.cues)))
    lbl = win._trans_label
    if lbl.text() != text:
        lbl.setText(text)
        lbl.setVisible(bool(text))
        tip = AC.tip("sub_toggle", also=("sub_next",))
        win.controls.b_cc.setToolTip(f"{tip}<br>{text}" if text else tip)
    for q in win.canvas.players():
        if q is not None and q.subs.video is not None:
            _on_open(win, q)


def _on_open(win, p):
    """영상을 열면 한 번: 자동 번역이 켜져 있으면 시작, 아니면 전에 번역한 것이 있을 때 바로 보인다"""
    s = _seen.get(p)
    if s is None or s[0] != p.load_id:
        s = _seen[p] = [p.load_id, time.monotonic(), None, False]
        video = p.subs.video

        def body(s=s):
            try:
                s[2] = subtrans.recall(video) or ""
            except OSError:
                s[2] = ""

        threading.Thread(target=body, daemon=True).start()
        return
    if s[3] or s[2] is None or p.subs.busy or time.monotonic() - s[1] < 0.6 or p.m._c.get("time-pos") is None:
        return
    tracks = [t for t in _tracks(p) if not _ours(t)]
    langs = [track_lang(t) for t in tracks]
    if None in langs:
        return
    s[3] = True
    if "ko" in langs or _run_of(p) is not None:
        return
    auto = auto_on(win) and subtrans.model_ready()
    if auto:
        usable = [(t, x) for t, x in zip(tracks, langs) if x in ("", "en", "ja", "zh") and t.get("codec") not in subtrans.IMAGE_CODECS]
        usable.sort(key=lambda tx: (not tx[1], not tx[0].get("selected")))
        if usable and not any(r.job.active for r in _runs.values()):
            translate(win, p, usable[0][0], user=False)
            return
    if s[2]:
        run = _runs[p] = Run(win, p, subtrans.Job(p.subs.video, restore=s[2]), False)
        run.job.start()


# ---------------- 모델 받기 ----------------
class ModelDialog(QDialog):
    """크기·인터넷·기기 안 번역을 알리고 동의를 받은 뒤 내려받는다. 닫으면 멈추고 받은 만큼 남는다."""

    def __init__(self, parent, then):
        super().__init__(parent)
        self.then = then
        self.cancel = threading.Event()
        self.thread = None
        self.got, self.result_code = 0, None
        self.setWindowTitle(tr("trans.model.title"))
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(12)
        self.text = QLabel(tr("trans.model.text"))
        self.text.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.hide()
        self.status = QLabel("")
        row = QHBoxLayout()
        row.addStretch(1)
        self.b_no = QPushButton(tr("trans.model.no"))
        self.b_yes = QPushButton(tr("trans.model.yes"))
        self.b_yes.setDefault(True)
        row.addWidget(self.b_no)
        row.addWidget(self.b_yes)
        for w in (self.text, self.bar, self.status):
            root.addWidget(w)
        root.addLayout(row)
        self.setFixedWidth(440)
        self.b_no.clicked.connect(self.reject)
        self.b_yes.clicked.connect(self.start)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.finished.connect(lambda _r: (self.cancel.set(), self.timer.stop()))

    def start(self):
        self.b_yes.hide()
        self.text.setMinimumHeight(self.text.heightForWidth(self.text.width()))     # 막대가 나와도 글이 안 잘리게 창이 커진다
        self.bar.show()
        self.adjustSize()
        self.cancel = cancel = threading.Event()
        self.result_code = None
        total = subtrans.MODEL_SIZE

        def body():
            def progress(n, _size):
                self.got = n

            try:
                subtrans.download(progress=progress, cancel=cancel)
                self.result_code = ""
            except subtrans.Cancelled:
                pass
            except subtrans.TransError as e:
                self.result_code = e.code
            except OSError:
                self.result_code = "net"

        part = subtrans.model_path().with_name(subtrans.MODEL_NAME + ".part")
        self.got = min(part.stat().st_size, total) if part.exists() else 0
        self.thread = threading.Thread(target=body, daemon=True)
        self.thread.start()
        self.timer.start(150)
        self.refresh()

    def refresh(self):
        total = subtrans.MODEL_SIZE
        self.bar.setValue(int(self.got * 1000 / total))
        self.status.setText(tr("trans.model.checking") if self.got >= total else
                            tr("trans.model.progress", n=f"{self.got / 1e6:,.0f}", total=f"{total / 1e6:,.0f}"))
        if self.result_code is None:
            return
        self.timer.stop()
        if self.result_code == "":
            self.accept()
            self.then()
            return
        self.status.setText(tr(f"trans.model.err.{self.result_code}"))
        self.b_yes.setText(tr("trans.model.retry"))
        self.b_yes.show()
        self.adjustSize()


def ask_model(win, then):
    global _dialog
    if _dialog is not None:
        try:
            if _dialog.isVisible():
                _dialog.raise_()
                return
        except RuntimeError:
            pass
    _dialog = ModelDialog(win, then)
    _dialog.show()      # 모달이 아니다: 받는 동안 영상을 계속 볼 수 있다
