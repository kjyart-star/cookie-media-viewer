"""mpv 인스턴스 1개 + 렌더 컨텍스트 래퍼 (슬롯 하나)."""
from __future__ import annotations

import hashlib
import locale
import os
import re
import tempfile
from pathlib import Path

from . import decoders
from .media import Sequence, disp

locale.setlocale(locale.LC_NUMERIC, "C")  # mpv 요구. Qt 초기화 뒤에도 canvas 에서 다시 호출한다.
import mpv  # noqa: E402

DEFAULT_FPS = 24.0
BACKWARD_BUDGET = 40 * 1024 * 1024  # 역재생 한 구간이 메모리에 올릴 최대 바이트(demuxer-max-bytes 150MiB 안쪽)
CACHE_DIR = Path(tempfile.gettempdir()) / "cookiemediaviewer-cache"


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
        if os.environ.get("ONEVIEW_HWDEC"):  # 측정·진단용 덮어쓰기(예: no, videotoolbox-copy)
            opts["hwdec"] = os.environ["ONEVIEW_HWDEC"]
        for kv in filter(None, os.environ.get("ONEVIEW_MPVOPTS", "").split(",")):  # 측정용: "k=v,k=v"
            k, v = kv.split("=", 1)
            opts[k.replace("-", "_")] = v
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
        self._native: tuple[int, int] | None = None  # GL 한계를 넘어 줄여서 읽는 중일 때 원본 해상도
        self._force = False
        self.m.event_callback("end-file")(self._on_end_file)
        self.m.event_callback("playback-restart")(self._on_restart)

    def _on_restart(self, _event):
        """탐색이 끝났다. libmpv 는 가끔(느린 4K 시퀀스) 탐색 뒤 새 프레임을 알리는 콜백을 빼먹어 이전 그림이 남는다
        -> 한 번 더 그리게 한다(그릴 새 프레임이 없으면 같은 그림을 다시 그릴 뿐)."""
        self._force = True
        self._signal()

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
            new = bool(self.ctx.update())
            force, self._force = self._force, False
            return new or force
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
        if self._native is not None:
            self._native = None
            self.m.vf = ""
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

    def cap_size(self, limit: int) -> bool:
        """원본 한 변이 GL 텍스처 한계(limit)를 넘으면 mpv 가 올리기 전에 줄여 읽게 한다(안 그러면 검은/깨진 화면).
        줄였으면 True. 원본 해상도는 native_size 로 계속 알 수 있다."""
        w, h = self.size
        if self._native is not None or max(w, h) <= limit:
            return False
        self._native = (w, h)
        k = limit / max(w, h)
        nw, nh = max(2, int(w * k) & ~1), max(2, int(h * k) & ~1)
        self.m.vf = f"scale=w={nw}:h={nh}:flags=area"
        return True

    @property
    def native_size(self) -> tuple[int, int]:
        """원본 표시 해상도(한계 때문에 줄여 읽는 중이어도 원본 값)"""
        return self._native or self.size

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

    def seek_fast(self, seconds: float):
        """키프레임 탐색(부정확하지만 빠름) — 타임라인을 끄는 동안 쓴다."""
        if self.has_media:
            self.m.command_async("seek", max(0.0, float(seconds)), "absolute+keyframes")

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
            if d < 0:
                self._tune_backward()
            self.m.play_direction = "backward" if d < 0 else "forward"
        except Exception:
            pass

    def _tune_backward(self):
        """역재생은 mpv 가 demuxer-backward-playback-step(기본 60초) 만큼을 한꺼번에 메모리에 올린다.
        ProRes 처럼 비트레이트가 높으면 그 양이 demuxer-max-bytes(150MiB)를 넘어 역재생이 멈춘다
        -> 구간 길이를 초당 바이트에 맞춰 줄인다(최소 1초)."""
        try:
            size, dur = float(self.m.file_size or 0), self.duration
        except Exception:
            return
        if size <= 0 or dur <= 0:
            return
        step = max(1.0, min(60.0, BACKWARD_BUDGET / (size / dur)))
        self.m["demuxer-backward-playback-step"] = step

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
    def high_depth(self) -> bool:
        """원본이 8bit 를 넘는가(10/12/16bit·float). 아니면 8bit FBO 로 충분하다."""
        try:
            fmt = (self.m.video_params or {}).get("pixelformat") or ""
        except Exception:
            return True
        return bool(re.search(r"p1[0-6]|f16|f32|48|64|gray1[0-6]|p010", str(fmt)))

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
