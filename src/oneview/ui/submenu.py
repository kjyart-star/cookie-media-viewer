"""자막 조작(메인 창 쪽): CC 단추·메뉴, 켜기/끄기·트랙·크기·위치·시간 맞추기, 끌어다 놓은 자막 붙이기. 로직은 oneview.subtitles."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QMenu

from .. import subtitles
from ..media import disp
from . import subtransui, windows
from .i18n import language, tr

DELAY_STEP, SCALE_STEP, POS_STEP = 0.1, 0.1, 5
VIEW_ACTIONS = (("sub_scale_down", "sub_scale_up"), ("sub_pos_up", "sub_pos_down"), ("sub_delay_minus", "sub_delay_plus"),
                ("sub_reset",))


def setup(win):
    subtitles.load_prefs(win.cfg)
    subtitles.PREFS["lang"] = language()
    ct = win.controls
    ct.b_cc.clicked.connect(lambda _c=False: toggle(win))
    ct.b_cc_menu.clicked.connect(lambda _c=False: popup(win))
    ct.b_cc.setContextMenuPolicy(Qt.CustomContextMenu)
    ct.b_cc.customContextMenuRequested.connect(lambda _p: popup(win))
    subtransui.setup(win)


def _player(win):
    return win.canvas.player(win.canvas.active_slot)


def build_menu(win) -> QMenu:
    m = QMenu(win)
    m.setToolTipsVisible(True)
    win._fill_tracks(m, "sub")
    m.addSeparator()
    m.addAction(win.qact["load_sub"])
    subtransui.add_menu(win, m)
    for group in VIEW_ACTIONS:
        m.addSeparator()
        for aid in group:
            m.addAction(win.qact[aid])
    return m


def popup(win):
    m = build_menu(win)
    m.setAttribute(Qt.WA_DeleteOnClose)
    b = win.controls.b_cc
    win._sub_menu = m
    m.popup(b.mapToGlobal(QPoint(0, -m.sizeHint().height())))     # 조작 막대가 화면 아래라서 위로


def sync(win):
    """단추 상태(_tick 에서): 자막이 없으면 흐리게, 영상이 아니면 메뉴 단추도"""
    subtitles.PREFS["lang"] = language()
    p = _player(win)
    video = p is not None and p.subs.video is not None
    tracks = p.tracks("sub") if video else []
    ct = win.controls
    ct.b_cc.setEnabled(bool(tracks))
    ct.b_cc.setChecked(bool(tracks) and subtitles.PREFS["on"] and any(t["selected"] for t in tracks))
    ct.b_cc_menu.setEnabled(video)


def _changed(win, text: str = ""):
    """모든 창·칸에 반영하고 저장, OSD"""
    for w in dict.fromkeys([win, *windows.all_windows()]):
        for p in w.canvas.players():
            if p is not None:
                p.apply_sub_prefs()
    subtitles.save_prefs(win.cfg)
    if text:
        win.overlay.show_osd("cc", text)


def set_on(win, on: bool):
    subtitles.PREFS["on"] = bool(on)
    _changed(win, tr("osd.sub_on" if on else "osd.sub_off"))


def toggle(win):
    p = _player(win)
    tracks = p.tracks("sub") if p is not None else []
    if not tracks:
        win.say(tr("say.no_sub"))
    else:
        shown = subtitles.PREFS["on"] and any(t["selected"] for t in tracks)
        if not shown and not any(t["selected"] for t in tracks):
            p.select_track("sub", tracks[0]["id"])
        set_on(win, not shown)
    sync(win)


def next_track(win):
    p = _player(win)
    tracks = p.tracks("sub") if p is not None else []
    if not tracks:
        win.say(tr("say.no_sub"))
        return
    i = next((k for k, t in enumerate(tracks) if t["selected"]), -1)
    t = tracks[(i + 1) % len(tracks)]
    p.select_track("sub", t["id"])
    subtitles.PREFS["on"] = True
    name = "  ".join(x for x in (t["lang"], disp(t["title"])) if x) or str(t["id"])
    _changed(win, tr("say.sub", name=name))


def delay(win, step: int):
    p = _player(win)
    if p is None or p.subs.video is None:
        return
    v = subtitles.set_delay(p.subs.video, subtitles.delay_for(p.subs.video) + step * DELAY_STEP)
    _changed(win, tr("osd.sub_delay", v=f"{v:+.1f}" if v else "0.0"))


def scale(win, step: int):
    v = subtitles.PREFS["scale"] = round(max(0.5, min(3.0, subtitles.PREFS["scale"] + step * SCALE_STEP)), 2)
    _changed(win, tr("osd.sub_scale", v=round(v * 100)))


def move(win, step: int):
    """step +1 = 위로"""
    v = subtitles.PREFS["pos"] = max(10, min(100, subtitles.PREFS["pos"] - step * POS_STEP))
    _changed(win, tr("osd.sub_pos", v=100 - v))


def reset(win):
    p = _player(win)
    if p is not None and p.subs.video is not None:
        subtitles.set_delay(p.subs.video, 0.0)
    subtitles.PREFS.update(scale=subtitles.DEFAULTS["scale"], pos=subtitles.DEFAULTS["pos"])
    _changed(win, tr("osd.sub_reset"))


def attach(win, paths: list, slot: int | None = None):
    """끌어다 놓은 자막 파일을 칸의 영상에"""
    slot = win.canvas.active_slot if slot is None else slot
    p = win.canvas.player(slot) or _player(win)
    if p is None or p.subs.video is None:
        win.say(tr("say.sub_no_video"))
        return
    for f in paths:
        p.add_subtitle(f)
    set_on(win, True)
    win.say(tr("say.sub", name=disp(Path(paths[-1]).name)))
