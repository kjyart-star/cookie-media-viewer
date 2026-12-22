"""mpv 인스턴스 1개 + 렌더 컨텍스트 래퍼 (슬롯 하나)."""
from __future__ import annotations

import hashlib
import locale
import os
import tempfile
from pathlib import Path

from . import decoders
from .media import Sequence, disp

locale.setlocale(locale.LC_NUMERIC, "C")  # mpv 요구. Qt 초기화 뒤에도 canvas 에서 다시 호출한다.
import mpv  # noqa: E402

DEFAULT_FPS = 24.0
CACHE_DIR = Path(tempfile.gettempdir()) / "oneview-cache"


class Player:
    """슬롯 하나의 재생기. GL 컨텍스트가 current 인 상태에서 create_render / render / free 를 부른다."""

    def __init__(self, on_update=None, headless: bool = False):
        locale.setlocale(locale.LC_NUMERIC, "C")
        opts = dict(
            vo="libmpv", hwdec="auto-safe", hr_seek="yes", keep_open="yes",
            image_display_duration="inf", osc="no", input_default_bindings="no",
            input_vo_keyboard="no", pause="yes", terminal="no",
        )
        if headless:  # 창·GL 없이 속성만 읽는 점검용(scripts/pathcheck.py)
            opts["vo"] = "null"
            opts["ao"] = "null"
        if os.environ.get("ONEVIEW_NOAUDIO"):
            opts["ao"] = "null"
        self.m = mpv.MPV(**opts)
        self.ctx: mpv.MpvRenderContext | None = None
        self._on_update = on_update or (lambda: None)
        self._pending = True
        self._gpa = None
        self.source: Path | Sequence | None = None
        self._seq_fps = DEFAULT_FPS
        self._seq_len = 0
        self._fallback_src: Path | None = None  # mpv 가 열다 실패하면 폴백 디코드할 원본
        self.m.event_callback("end-file")(self._on_end_file)

    def _on_end_file(self, event):
        src, self._fallback_src = self._fallback_src, None
        if src is None or event.as_dict().get("reason") not in (b"error", "error"):
            return
        alt = decoders.fallback_decode(src)
        if alt is not None:
            self.m.loadfile(str(alt))
            self._pending = True

    # ---- 렌더 ----
    def create_render(self, get_proc_address):
        """get_proc_address(name:bytes) -> int. GL 컨텍스트가 current 여야 한다."""
        self._gpa = mpv.MpvGlGetProcAddressFn(lambda _ud, name: get_proc_address(name))
        self.ctx = mpv.MpvRenderContext(self.m, "opengl", opengl_init_params={"get_proc_address": self._gpa})
        self.ctx.update_cb = self._signal

    def _signal(self):
        self._pending = True
        self._on_update()

    def take_update(self) -> bool:
        """새 프레임이 있으면 True (ctx.update 포함)."""
        if not self.ctx:
            return False
        if self._pending:
            self._pending = False
            return bool(self.ctx.update())
        return False

    def render(self, fbo: int, w: int, h: int, internal_format: int):
        self.ctx.render(opengl_fbo={"w": w, "h": h, "fbo": fbo, "internal_format": internal_format}, flip_y=False)

    def free(self):
        """GL 컨텍스트가 current 인 상태에서."""
        if self.ctx:
            self.ctx.free()
            self.ctx = None
        self.m.terminate()

    # ---- 불러오기 ----
    def load(self, source, fps: float = DEFAULT_FPS):
        """파일 경로(str/Path) 또는 Sequence. 불러온 뒤 정지 상태."""
        self.m.pause = True
        if isinstance(source, Sequence):
            self.source = source
            self._seq_fps = float(fps)
            files = source.frame_files()
            self._seq_len = len(files)
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            key = hashlib.md5(str(files[0]).encode()).hexdigest()[:12]
            lst = CACHE_DIR / f"seq-{key}.txt"
            lst.write_text("\n".join(str(f) for f in files) + "\n", encoding="utf-8")
            self.m["mf-fps"] = self._seq_fps
            self.m.loadfile(f"mf://@{lst}")
        else:
            self.source = Path(source)
            self._seq_len = 0
            self._fallback_src = None
            target = self.source
            if decoders.needs_fallback(target):  # RAW: 먼저 풀어서 로드
                target = decoders.fallback_decode(target) or target
            elif target.suffix.lower() in (".heic", ".heif", ".psd", ".psb", ".svg"):
                self._fallback_src = target  # mpv 실패(end-file error) 시 폴백으로 재시도
            self.m.loadfile(str(target))
        self._pending = True

    def stop(self):
        self.m.command("stop")
        self.source = None

    # ---- 재생 ----
    def play(self):
        self.m.pause = False

    def pause(self):
        self.m.pause = True

    @property
    def paused(self) -> bool:
        return bool(self.m.pause)

    @property
    def speed(self) -> float:
        return float(self.m.speed)

    @speed.setter
    def speed(self, v: float):
        self.m.speed = max(0.1, min(8.0, float(v)))

    def seek(self, seconds: float):
        """절대 위치(초)로 정확히 이동."""
        if self.has_media:
            self.m.command_async("seek", max(0.0, float(seconds)), "absolute+exact")

    def seek_frame(self, n: int):
        # mpv 의 정확 탐색은 프레임 사이 시각이면 다음 프레임을 보여 준다 -> n 프레임 직전으로 겨냥
        n = max(0, int(n))
        self.seek(max(0.0, n - 0.25) / self.fps)

    def step(self, delta: int):
        if delta > 0:
            self.m.command_async("frame-step")
        elif delta < 0:
            self.m.command_async("frame-back-step")

    def set_loop(self, on: bool):
        self.m.loop_file = "inf" if on else "no"

    def set_mute(self, on: bool):
        self.m.mute = bool(on)

    def set_volume(self, v: float):
        self.m.volume = max(0.0, min(130.0, float(v)))

    def set_direction(self, d: int):
        """+1 정방향, -1 역방향(mpv play-direction). 시퀀스는 sync 가 직접 탐색하므로 건드리지 않는다."""
        if isinstance(self.source, Sequence):
            return
        try:
            self.m.play_direction = "backward" if d < 0 else "forward"
        except Exception:
            pass

    # ---- 오디오·자막 트랙 ----
    def tracks(self, kind: str) -> list[dict]:
        """kind: 'audio' | 'sub'. [{id, title, lang, selected}]"""
        try:
            tl = self.m.track_list or []
        except Exception:
            return []
        return [{"id": t.get("id"), "title": t.get("title") or "", "lang": t.get("lang") or "",
                 "selected": bool(t.get("selected")), "external": bool(t.get("external"))}
                for t in tl if t.get("type") == kind]

    def select_track(self, kind: str, tid):
        """tid=None 이면 끔"""
        prop = "aid" if kind == "audio" else "sid"
        self.m[prop] = tid if tid is not None else "no"

    def add_subtitle(self, path) -> None:
        self.m.command("sub-add", str(path), "select")

    # ---- 속성 ----
    @property
    def has_media(self) -> bool:
        return self.source is not None and self.size != (0, 0)

    @property
    def size(self) -> tuple[int, int]:
        """표시 해상도(회전·SAR 반영). 아직 모르면 (0, 0)."""
        try:
            w, h = self.m.dwidth, self.m.dheight
        except Exception:
            return (0, 0)
        return (int(w), int(h)) if w and h else (0, 0)

    @property
    def fps(self) -> float:
        if isinstance(self.source, Sequence):
            return self._seq_fps
        try:
            f = self.m.container_fps or self.m.estimated_vf_fps
        except Exception:
            f = None
        return float(f) if f else DEFAULT_FPS

    @property
    def duration(self) -> float:
        d = self.m.duration
        return float(d) if d else 0.0

    @property
    def time_pos(self) -> float:
        t = self.m.time_pos
        return float(t) if t is not None else 0.0

    @property
    def frame_count(self) -> int:
        if self._seq_len:
            return self._seq_len
        return max(1, round(self.duration * self.fps)) if self.duration else 1

    @property
    def frame(self) -> int:
        """현재 프레임 번호(0 기준). mpv 의 estimated-frame-number."""
        n = self.m.estimated_frame_number
        return int(n) if n is not None else 0

    @property
    def eof(self) -> bool:
        return bool(self.m.eof_reached)

    @property
    def title(self) -> str:
        if isinstance(self.source, Sequence):
            return self.source.label
        return disp(self.source.name) if self.source else ""
