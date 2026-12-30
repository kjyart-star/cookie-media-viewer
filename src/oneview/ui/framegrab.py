"""프레임 캡처(PNG 저장)·프레임 복사(클립보드): 지금 보이는 프레임을 원본 해상도로.

그림은 화면을 그리는 mpv 렌더러로 원본 크기 FBO 에 다시 그려 읽는다(canvas.grab_frame) — 색·프레임이 화면과 같고
하드웨어 디코딩에서도 된다. 확대·이동·창 크기·비교 레이아웃·라벨·채널/노출/감마·회전/뒤집기 단축키는 안 들어가고,
파일의 회전 정보와 픽셀 비율은 반영된다.

정지 중에는 탐색·한 프레임 이동이 다 그려진 뒤(SETTLE 동안 위치가 안 바뀜)에 읽어 번호와 그림이 같다.
재생 중에는 누른 순간의 그림을 바로 읽는다. 이때 번호는 mpv 재생 위치라 그림과 한 프레임 다를 수 있다(mpv 는 그려진 프레임의 시각을 안 알려 준다).
"""
from __future__ import annotations

import os
import re
import sys
import time
import unicodedata
import uuid
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QCoreApplication, QIODevice, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QImage

from ..media import Sequence, classify, disp
from .daemonpool import DaemonPool
from .i18n import tr

SETTLE = 0.15       # 정지 중: 위치가 이만큼 안 바뀌어야 읽는다
TIMEOUT = 2.5       # 그래도 안 멎으면 지금 그림으로
NAME_BYTES = 200    # 파일 이름 최대 길이(UTF-8 바이트)

_pool = DaemonPool(1)   # 한 개라 이름 고르기(_2, _3)가 서로 겹치지 않는다
_quit_hooked = False


def set_clipboard(img: QImage) -> None:
    """클립보드에 넣는 한 곳(시험은 이것을 갈아 끼워 실제 클립보드를 건드리지 않는다)"""
    QGuiApplication.clipboard().setImage(img)


def _motion(p) -> bool:
    """시간이 있는 그림(영상·시퀀스·움직이는 이미지). 표지 그림이 든 음악 파일은 아님"""
    return (p is not None and p.source is not None and p.has_media and not p.is_still
            and (isinstance(p.source, Sequence) or classify(p.source) != "audio"))


def _still(p) -> bool:
    return p is not None and p.has_media and p.is_still


def pick(canvas, stills: bool) -> int | None:
    """대상 칸: 선택 칸이 먼저, 그다음 화면에 보이는 칸. 움직이는 칸이 정지 이미지보다 먼저(stills 면 이미지도)."""
    order = [canvas.active_slot] + [i for a, b, _r in canvas.cell_rects() for i in (a, b) if i >= 0]
    for ok in (_motion, _still) if stills else (_motion,):
        for i in order:
            if ok(canvas.player(i)):
                return i
    return None


def safe_stem(stem: str, tail: str) -> str:
    """파일 이름에 못 쓰는 글자를 바꾸고, tail 을 붙여도 NAME_BYTES 를 안 넘게 자른다."""
    s = unicodedata.normalize("NFC", stem.encode("utf-8", "replace").decode("utf-8"))
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", s).strip(" .") or "frame"
    while len((s + tail).encode("utf-8")) > NAME_BYTES:
        s = s[:-1]
    return s


def save_png(img: QImage, folder: Path, stem: str, number: int) -> Path:
    """folder/<stem>_f<번호 6자리>.png (있으면 _2, _3…). 임시 이름으로 다 쓴 뒤 바꾼다. 실패하면 OSError."""
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    if not img.save(buf, "PNG"):
        raise OSError("PNG encode failed")
    folder.mkdir(parents=True, exist_ok=True)
    tail = f"_f{number:06d}"
    name = safe_stem(stem, tail + "_9999.png") + tail
    path, n = folder / f"{name}.png", 1
    while path.exists():
        n += 1
        path = folder / f"{name}_{n}.png"
    tmp = folder / f".cmv-{uuid.uuid4().hex}.tmp"
    try:
        tmp.write_bytes(data.data())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


class _Job:
    def __init__(self, fn):
        self.run = fn


class FrameGrab(QObject):
    saved = Signal(object, object, int)     # (경로 | None, 오류 | None, 화면 프레임 번호)

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self._busy = False
        self.saved.connect(self._saved)
        global _quit_hooked
        if not _quit_hooked:    # 저장하자마자 끝내도 파일이 남게
            _quit_hooked = True
            QCoreApplication.instance().aboutToQuit.connect(lambda: _pool.waitForDone(3000))

    # ---- 단추 ----
    def update_buttons(self):
        w = self.win
        on = w.model_path is None
        w.controls.b_capture.setEnabled(on and pick(w.canvas, False) is not None)
        w.controls.b_copy.setEnabled(on and pick(w.canvas, True) is not None)

    # ---- 요청 ----
    def capture(self):
        self._request(False)

    def copy(self):
        self._request(True)

    def _request(self, to_clipboard: bool):
        w = self.win
        if self._busy or getattr(w, "_key_repeat", False):
            return
        slot = pick(w.canvas, to_clipboard) if w.mode == "viewer" and w.model_path is None else None
        if slot is None:
            self._tell("copy" if to_clipboard else "camera", tr("say.no_picture" if to_clipboard else "say.no_video"))
            return
        p = w.canvas.player(slot)
        self._busy = True
        if w.sync.playing or p.is_still:
            self._take(p, to_clipboard)
        else:
            now = time.monotonic()
            self._settle(p, to_clipboard, p.load_id, now, now, p.time_pos)

    def _settle(self, p, to_clipboard, load_id, start, since, pos):
        if p.load_id != load_id or p not in self.win.canvas.players():   # 그 사이 다른 파일을 열었다
            self._busy = False
            return
        now = time.monotonic()
        seeking = bool(p._seeking) and now - p._seeking < 1.5
        if seeking or not p._step_q.empty() or p.time_pos != pos:
            since, pos = now, p.time_pos
        if now - since >= SETTLE or now - start >= TIMEOUT:
            self._take(p, to_clipboard)
        else:
            QTimer.singleShot(15, self, lambda: self._settle(p, to_clipboard, load_id, start, since, pos))

    # ---- 그림 얻기 ----
    def _take(self, p, to_clipboard: bool):
        src = p.source
        number, stem = None, ""
        if not p.is_still:
            n = max(0, min(p.frame, p.frame_count - 1))
            if isinstance(src, Sequence):
                number, stem = src.first + n, src.prefix.rstrip(" ._-") or src.folder.name
            else:
                number, stem = n + 1, Path(disp(src.name)).stem
        if isinstance(src, Sequence) and p.cache_view and p._cache_native:
            self._from_original(src.frame_files()[n], lambda img: self._deliver(img, to_clipboard, number, stem))
            return
        try:
            img = self.win.canvas.grab_frame(self.win.canvas.players().index(p))
        except Exception:    # noqa: BLE001 — 그리기 오류(메모리 부족 등): 알리고 다음 누름을 받는다
            sys.excepthook(*sys.exc_info())
            img = None
        self._deliver(img, to_clipboard, number, stem)

    def _from_original(self, file: Path, done):
        """줄여 만든 캐시를 보는 중: 그 프레임의 원본 파일을 따로 한 번 열어 원본 해상도로 읽는다(보던 화면·재생은 그대로)."""
        canvas = self.win.canvas
        p = canvas.open_player(file)
        start = time.monotonic()

        def poll():
            p.take_update()
            ready = p.size != (0, 0) and not p._seek_rendered    # 첫 화면까지 열렸다
            if ready or p.failed or time.monotonic() - start > 10:
                img = canvas.grab_player(p) if ready else None
                canvas.close_player(p)
                done(img)
            else:
                QTimer.singleShot(15, self, poll)
        poll()

    def _deliver(self, img, to_clipboard: bool, number, stem: str):
        self._busy = False
        if img is None or img.isNull():
            self._tell("copy" if to_clipboard else "camera", tr("say.copy_fail" if to_clipboard else "osd.frame_fail"))
            return
        if to_clipboard:
            set_clipboard(img)
            self._tell("copy", tr("osd.image_copied") if number is None else tr("osd.frame_copied", n=number))
            return
        folder = self.win.screenshot_dir()

        def job():
            try:
                result = (save_png(img, folder, stem, number), None)
            except OSError as e:
                result = (None, e)
            try:
                self.saved.emit(*result, number)
            except RuntimeError:    # 창이 먼저 닫혔다
                pass
        _pool.start(_Job(job))

    def _saved(self, path, error, number: int):
        if path is None:
            self.win.overlay.show_osd("camera", tr("osd.frame_fail"))
            self.win.say(tr("say.frame_fail", why=error.strerror or str(error)))
            return
        name = self.win.fontMetrics().elidedText(disp(path.name), Qt.ElideMiddle, 320)
        self.win.overlay.show_osd("camera", tr("osd.frame_saved", n=number), sub=name)
        self.win.say(tr("say.saved", path=path))

    def _tell(self, kind: str, text: str):
        self.win.overlay.show_osd(kind, text)
        self.win.say(text)
