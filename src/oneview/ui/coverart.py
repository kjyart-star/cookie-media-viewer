"""소리 파일에 포함된 앨범 그림·곡 정보: 읽기·썸네일 캐시·배치·그리기.

- 헤드리스 mpv 로 읽는다. ID3 APIC·covr·FLAC PICTURE·METADATA_BLOCK_PICTURE·WM/Picture 는 ffmpeg 이 풀어 「그림 트랙」으로 준다.
- 폴더의 cover.jpg 같은 바깥 파일은 쓰지 않는다(cover_art_auto=no).
- 재생기(player.py)는 그림 트랙을 고르지 않는다. 그림은 표시층(overlay)이 그리므로 재생은 그림 없는 소리 파일과 같다.
"""
from __future__ import annotations

import locale
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QRectF, QSizeF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter

from .. import decoders
from . import theme, waveform

TIMEOUT = 20.0
MAX_SIDE = 2048             # 이보다 큰 그림은 mpv 안에서 줄여 받는다
MAX_UP = 2.0                # 화면에서 키우는 한계(원본의 배)
CACHE_VER = "-art1"         # 파형 캐시(-wave1)와 다른 키 — 옛 캐시가 있어도 그림을 찾아본다
SHRINK = f"lavfi=[scale=w='min({MAX_SIDE},iw)':h='min({MAX_SIDE},ih)':force_original_aspect_ratio=decrease]"


@dataclass(frozen=True)
class Info:
    image: QImage | None = None
    title: str = ""
    artist: str = ""
    album: str = ""
    duration: float = 0.0


def fix_text(s) -> str:
    """태그 글 정리. CP949 로 적고 Latin-1 이라고 표시한 ID3(옛 한글 mp3)는 한글로 되돌린다."""
    s = " ".join(str(s or "").replace("\0", " ").split())[:300]
    if s.isascii() or any(ord(c) > 0xFF for c in s):
        return s
    try:
        k = s.encode("latin-1").decode("cp949")
    except UnicodeError:
        return s
    return k if any("\uac00" <= c <= "\ud7a3" for c in k) else s      # 한글 음절이 나올 때만


# ---------------- 읽기 ----------------
def read(path: Path, cancelled=lambda: False) -> Info | None:
    """그림(앞표지 우선)과 곡 정보. 열지 못하면(깨진 파일·취소) None."""
    from .thumbs import _Loader

    try:
        locale.setlocale(locale.LC_NUMERIC, "C")
        import mpv

        m = mpv.MPV(vo="null", ao="null", pause="yes", terminal="no", hwdec="no", keep_open="yes", sid="no",
                    audio_display="no", cover_art_auto="no", **decoders.MPV_NO_SCRIPTS)
    except Exception:  # noqa: BLE001
        return None
    try:
        loader = _Loader(m)
        if not loader.load(path, "0", TIMEOUT, cancelled):
            return None
        duration = float(m.duration or 0.0)
        try:
            tags = {str(k).lower(): v for k, v in (m.metadata or {}).items()}
        except Exception:  # noqa: BLE001  (글자를 풀 수 없는 태그)
            tags = {}
        image = None
        try:
            pics = [t for t in (m.track_list or []) if t.get("type") == "video" and t.get("albumart")]
            if pics:
                best = next((t for t in pics if "front" in str((t.get("metadata") or {}).get("comment", "")).lower()), pics[0])
                if max(int(best.get("demux-w") or 0), int(best.get("demux-h") or 0)) > MAX_SIDE:
                    m.vf = SHRINK
                m.vid = best["id"]
                if loader.load(path, "0", TIMEOUT, cancelled):
                    r = m.command("screenshot-raw", "video")
                    w, h, stride = int(r["w"]), int(r["h"]), int(r["stride"])
                    image = QImage(bytes(r["data"]), w, h, stride, QImage.Format_RGB32).copy()
        except Exception:  # noqa: BLE001  (깨진 그림은 없는 것으로)
            image = None
        if cancelled():
            return None
        return Info(image, fix_text(tags.get("title")), fix_text(tags.get("artist")), fix_text(tags.get("album")), duration)
    except Exception:  # noqa: BLE001
        return None
    finally:
        try:
            m.terminate()
        except Exception:  # noqa: BLE001
            pass


# ---------------- 썸네일 캐시 ----------------
def thumb(path: Path, size: int, cancelled=lambda: False) -> tuple[QImage, float, bool] | None:
    """(앨범 그림 썸네일, 길이초, 캐시에서 읽었는가). 그림이 없으면 None. <키>.art 에 「그림 있음 여부·길이」를 남겨 다시 읽지 않는다."""
    from .thumbs import thumb_dir

    try:
        key = decoders.cache_key(path, CACHE_VER)
    except OSError:
        return None
    meta, jpg = thumb_dir() / f"{key}.art", thumb_dir() / f"{key}.jpg"
    try:
        has, dur = meta.read_text().split()
        if has == "0":
            return None
        img = QImage(str(jpg))
        if not img.isNull():
            return img, float(dur), True
    except (OSError, ValueError):
        pass
    info = read(path, cancelled)
    if info is None:
        return None
    img = info.image
    if img is not None and max(img.width(), img.height()) > size:
        img = img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    try:
        meta.parent.mkdir(parents=True, exist_ok=True)
        if img is not None:
            tmp = jpg.with_suffix(f".{threading.get_ident()}.part")
            if img.save(str(tmp), "JPEG", 88):
                os.replace(tmp, jpg)
        meta.write_text(f"{int(img is not None)} {info.duration:.3f}")
    except OSError:
        pass
    return None if img is None else (img, info.duration, False)


# ---------------- 뷰어용 저장소 ----------------
class _Covers(waveform.WaveStore):
    MAX = 8                      # 그림은 크다
    loader = staticmethod(read)


class AudioStore(waveform.WaveStore):
    """파형(get)과 앨범 그림·곡 정보(cover). 둘 다 바로 돌아오고 만들어지면 ready."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._covers = _Covers(self)
        self._covers.ready.connect(self.ready)

    def cover(self, path: Path) -> Info | None:
        return self._covers.get(path)

    def shutdown(self):
        super().shutdown()
        self._covers.shutdown()


# ---------------- 배치·그리기 ----------------
def _fit(src: QSizeF, w: float, h: float) -> QSizeF:
    k = min(MAX_UP, w / max(1.0, src.width()), h / max(1.0, src.height()))
    return QSizeF(src.width() * k, src.height() * k)


def layout(cell: QRectF, info: Info | None) -> dict:
    """그림이 없으면 waveform.layout 그대로. 있으면 art 와(칸이 넉넉하면) wave·name·sub·info.
    규칙: 가로가 세로의 1.6배 이상(그리고 420 이상)이면 그림 왼쪽·파형 오른쪽, 아니면 그림 위·파형 아래."""
    if info is None or info.image is None:
        return waveform.layout(cell)
    src = QSizeF(info.image.size())
    W, H = cell.width(), cell.height()
    side = W >= 420 and H >= 200 and W >= H * 1.6
    # 위는 슬롯 라벨, 아래는 화면 표시(OSD: 재생·음량) 자리를 비운다
    area = cell.adjusted(16, 36, -16, -min(90.0, max(12.0, H - 250)))
    name_h, sub_h, info_h, gap = 22.0, 18.0 if (info.artist or info.album) else 0.0, 18.0, 14.0
    text_h = name_h + sub_h + info_h

    def rows(x: float, y: float, w: float, wave_h: float) -> dict:
        wave = QRectF(x, y, w, wave_h)
        name = QRectF(x, wave.bottom() + gap, w, name_h)
        sub = QRectF(x, name.bottom(), w, sub_h)
        return {"wave": wave, "name": name, "sub": sub, "info": QRectF(x, sub.bottom(), w, info_h)}

    if side:
        art = _fit(src, area.width() * 0.45, area.height())
        cw = min(720.0, area.width() - art.width() - 32)
        wave_h = max(36.0, min(area.height() - gap - text_h, area.height() * 0.4, 220.0))
        left = area.center().x() - (art.width() + 32 + cw) / 2
        out = rows(left + art.width() + 32, area.center().y() - (wave_h + gap + text_h) / 2, cw, wave_h)
        out["art"] = QRectF(left, area.center().y() - art.height() / 2, art.width(), art.height())
        return out
    wave_h = max(44.0, min(area.height() * 0.2, 160.0))
    art_room = area.height() - wave_h - gap * 2 - text_h
    if W < waveform.MIN_FULL[0] or art_room < 56:       # 작은 칸: 그림만
        art = _fit(src, W * 0.8, H * 0.7)
        return {"art": QRectF(cell.center().x() - art.width() / 2, cell.center().y() - art.height() / 2,
                              art.width(), art.height())}
    art = _fit(src, area.width(), art_room)
    top = area.center().y() - (art.height() + gap + wave_h + gap + text_h) / 2
    w = min(area.width(), W * 0.86)
    out = rows(cell.center().x() - w / 2, top + art.height() + gap, w, wave_h)
    out["art"] = QRectF(cell.center().x() - art.width() / 2, top, art.width(), art.height())
    return out


_scaled: OrderedDict[tuple, QImage] = OrderedDict()     # 재생 머리가 움직일 때마다 큰 그림을 다시 줄이지 않게


def _draw_art(p: QPainter, r: QRectF, img: QImage):
    dpr = p.device().devicePixelRatioF()
    key = (img.cacheKey(), max(1, round(r.width() * dpr)), max(1, round(r.height() * dpr)))
    pic = _scaled.get(key)
    if pic is None:
        pic = _scaled[key] = img.scaled(key[1], key[2], Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        while len(_scaled) > 8:
            _scaled.popitem(last=False)
    p.drawImage(r, pic)


def paint(p: QPainter, at: dict, info: Info, wave, played_frac_of, base_font: QFont, title: str, detail: str):
    """at = layout(). played_frac_of(rect) -> 재생 머리 x. title 은 태그가 없을 때 쓸 파일 이름."""
    p.save()
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    _draw_art(p, at["art"], info.image)
    r = at.get("wave")
    if r is not None:
        if wave is not None:
            x = played_frac_of(r)
            waveform.draw_wave(p, r, wave.peaks, x)
            p.fillRect(QRectF(x - 1, r.top() - 6, 2, r.height() + 12), QColor("#f2f2f4"))
        lines = (("name", info.title or title, 15, True, theme.FG),
                 ("sub", "  ·  ".join(t for t in (info.artist, info.album) if t), 13, False, theme.FG),
                 ("info", detail, 12, False, theme.FG_DIM))
        for key, text, px, bold, color in lines:
            if not text:
                continue
            f = QFont(base_font)
            f.setPixelSize(px)
            f.setBold(bold)
            p.setFont(f)
            p.setPen(QColor(color))
            p.drawText(at[key], Qt.AlignCenter, QFontMetrics(f).elidedText(text, Qt.ElideRight, int(at[key].width())))
    p.restore()
