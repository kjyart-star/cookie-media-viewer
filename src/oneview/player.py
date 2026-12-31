"""mpv 인스턴스 1개 + 렌더 컨텍스트 래퍼 (슬롯 하나)."""
from __future__ import annotations

import hashlib
import locale
import os
import re
import tempfile
import threading
import time
import queue
from collections import deque
from pathlib import Path

from . import decoders, subtitles
from .media import IMAGE_EXT, Sequence, classify, disp

locale.setlocale(locale.LC_NUMERIC, "C")  # mpv 요구. Qt 초기화 뒤에도 canvas 에서 다시 호출한다.
import mpv  # noqa: E402

DEFAULT_FPS = 24.0
BACKWARD_BUDGET = 40 * 1024 * 1024  # 역재생 한 구간이 메모리에 올릴 최대 바이트(demuxer-max-bytes 150MiB 안쪽)
CACHE_DIR = Path(tempfile.gettempdir()) / "cookiemediaviewer-cache"
# 시퀀스를 열 때만 바꾸는 mpv 옵션(영상은 기본값으로 되돌린다). 근거: scripts/seqbench.py 실측, docs/seq-cache-design.md
#  framedrop: 기본 vo 는 늦으면 「이미 디코드한 프레임을 버려」 4K JPEG·EXR 60fps 가 오히려 10fps 로 무너졌다(디코드가 한계인데 버리는 일까지 함).
#  no 는 모든 프레임을 보여 주고 느리면 천천히 간다 -> 진행 속도는 Player.measured_fps 로 알 수 있다.
SEQ_OPTS = {"framedrop": "no"}
VIDEO_OPTS = {"framedrop": "vo"}
# 「모든 프레임(느려져도 안 건너뜀) / 실시간(느리면 건너뜀)」 선택. 종류별 기본: 시퀀스 모든 프레임, 영상 실시간. 메인 창이 설정에서 읽어 바꾼다.
FRAME_ALL = {"seq": True, "video": False}


def framedrop_value(all_frames: bool) -> str:
    """모든 프레임 = mpv framedrop=no, 실시간 = vo(늦으면 표시 프레임을 건너뜀)"""
    return "no" if all_frames else "vo"


# GUI 스레드가 mpv 코어를 기다리지 않게 하는 속성 창구.
# 읽기 = observe_property 캐시, 쓰기 = command_async("set"). 코어는 VO 의 render 를 200ms 씩 기다리는 일이 있어
# 동기 속성 읽기/쓰기를 GUI 스레드에서 하면 서로 기다리며 넘길 때마다 수백 ms 가 샌다.
_OBSERVED = ("dwidth", "dheight", "duration", "container-fps", "estimated-vf-fps", "time-pos",
             "eof-reached", "pause", "speed", "video-params", "chapter-list", "track-list", "file-size", "volume", "mute",
             "frame-drop-count", "decoder-frame-drop-count", "vo-delayed-frame-count", "path")
_FILE_PROPS = frozenset(("dwidth", "dheight", "duration", "container-fps", "estimated-vf-fps",
                         "time-pos", "eof-reached", "video-params", "chapter-list", "track-list", "file-size", "path"))
_WRITTEN = frozenset(("pause", "speed", "volume", "mute"))  # 쓴 값을 바로 캐시에 반영하는 속성(늦게 온 옛 이벤트는 무시)


class _Props:
    def __init__(self, m):
        object.__setattr__(self, "_m", m)
        object.__setattr__(self, "_c", {"pause": True, "speed": 1.0, "volume": 100.0, "mute": False})
        object.__setattr__(self, "_exp", {})      # 이름 -> (쓴 값, 만료 시각)
        object.__setattr__(self, "_closed", False)
        object.__setattr__(self, "_th", None)
        object.__setattr__(self, "_rq", queue.Queue())
        object.__setattr__(self, "_tp", deque(maxlen=512))  # (단조 시각, time-pos) 최근 표본 — Player.measured_fps 용
        object.__setattr__(self, "_hold", 0.0)    # 이 시각까지(또는 start/end-file 까지) 파일 속성 이벤트 무시
        for n in _OBSERVED:
            m.observe_property(n, self._on_prop)
        m.event_callback("start-file")(self._release)
        m.event_callback("end-file")(self._release)
        for ev in ("file-loaded", "video-reconfig", "playback-restart"):
            m.event_callback(ev)(self._loaded)

    def _release(self, _event):
        object.__setattr__(self, "_hold", 0.0)

    def _loaded(self, _event):
        """같은 값으로 다시 열면(시퀀스 fps 바꾸기 등) mpv 가 변경 알림을 합쳐서 안 보내므로, 열린 직후 한 번 직접 읽어 캐시를 채운다.
        mpv 이벤트 스레드 안에서 읽으면 죽는다 -> 별도 작업 스레드에서 읽는다(GUI 는 안 기다림)."""
        object.__setattr__(self, "_hold", 0.0)
        if self._closed:
            return
        if self._th is None:
            object.__setattr__(self, "_th", threading.Thread(target=self._refresh_loop, daemon=True))
            self._th.start()
        self._rq.put(1)

    def _refresh_loop(self):
        while True:
            self._rq.get()
            if self._closed:
                return
            time.sleep(0.03)          # 짧은 사이 몰린 이벤트는 한 번에
            while not self._rq.empty():
                self._rq.get_nowait()
            for n in _FILE_PROPS:
                if self._closed:
                    return
                try:
                    v = getattr(self._m, n.replace("-", "_"))
                except Exception:  # noqa: BLE001  (아직 없는 속성)
                    continue
                if v is not None and n not in ("time-pos", "eof-reached"):  # 시각·끝 여부는 계속 오는 알림이 맡는다(옛 값으로 덮지 않게)
                    self._c[n] = v

    def close(self):
        """mpv 를 끝내기 전에 불러서 읽기 스레드를 멈춘다."""
        object.__setattr__(self, "_closed", True)
        self._rq.put(1)
        if self._th is not None:
            self._th.join(1.0)

    def _on_prop(self, name, v):
        if name == "time-pos":
            if v is not None:
                self._tp.append((time.monotonic(), float(v)))
            else:
                self._tp.clear()
        if name in _FILE_PROPS and time.monotonic() < self._hold:
            return
        e = self._exp.get(name)
        if e is not None:
            if v != e[0] and time.monotonic() < e[1]:
                return
            self._exp.pop(name, None)
        self._c[name] = v

    def reset_file(self):
        """새 파일을 불러오기 시작/정지: 이전 파일의 값을 버리고 새 파일의 첫 이벤트까지 옛 이벤트를 무시한다."""
        for n in _FILE_PROPS:
            self._c[n] = None
        object.__setattr__(self, "_hold", time.monotonic() + 0.5)

    def __getattr__(self, name):
        k = name.replace("_", "-")
        if k in _OBSERVED:
            return self._c.get(k)
        return getattr(self._m, name)

    def __setattr__(self, name, v):
        k = name.replace("_", "-")
        self[k] = v

    def __setitem__(self, name, v):
        k = name.replace("_", "-")
        sv = "yes" if v is True else "no" if v is False else str(v)
        if k in _WRITTEN:
            self._exp[k] = (v, time.monotonic() + 0.3)
            self._c[k] = v
        self._m.command_async("set", k, sv)

    def __getitem__(self, name):
        return self._m[name]

    def loadfile(self, f, opts: str = "", *a, **k):
        """opts: 이 파일에만 쓰는 옵션 "k=v,k=v"(예: mf-fps=12,start=3.5)"""
        if opts:
            self._m.command_async("loadfile", str(f), "replace", "-1", opts)
        else:
            self._m.command_async("loadfile", str(f), "replace")

    def command(self, *a, **k):
        if a and a[0] == "stop":
            return self._m.command_async(*a)
        return self._m.command(*a, **k)


class Player:
    """슬롯 하나의 재생기. GL 컨텍스트가 current 인 상태에서 create_render / render / free 를 부른다."""

    def __init__(self, on_update=None, headless: bool = False):
        locale.setlocale(locale.LC_NUMERIC, "C")
        opts = dict(
            vo="libmpv", hwdec="auto-safe", hr_seek="yes", keep_open="yes",
            image_display_duration="inf", input_default_bindings="no",
            input_vo_keyboard="no", pause="yes", terminal="no", audio_display="no", **decoders.MPV_NO_SCRIPTS,
            **subtitles.mpv_options(),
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
        self._user_opts = {k.replace("-", "_") for k in (kv.split("=", 1)[0] for kv in filter(None, os.environ.get("ONEVIEW_MPVOPTS", "").split(",")))}
        self._mpv = mpv.MPV(**opts)
        self.m = _Props(self._mpv)
        self.ctx: mpv.MpvRenderContext | None = None
        self._on_update = on_update or (lambda: None)
        self._pending = True
        self._gpa = None
        self.source: Path | Sequence | None = None
        self._seq_fps = DEFAULT_FPS
        self._seq_len = 0
        self._reload_until = 0.0            # reload_fps 직후 이 시각까지는 time-pos 가 비어 있어도(새 파일 시작 알림) 열기 전 위치를 쓴다
        self._reload_tp = 0.0
        self._seq_list: Path | None = None  # 지금 열린 시퀀스 프레임 목록 파일(@목록) — 캐시로 교체하면 캐시 목록
        self._orig_list: Path | None = None  # 원본 프레임 목록(캐시 교체 전·후 모두 보관)
        self._cache_native: tuple[int, int] | None = None  # 줄여 만든 캐시를 보는 중일 때 원본 해상도(화면 배율을 원본 기준으로 두려고)
        self.failed = False                 # mpv 가 지금 파일을 열지 못했다(깨진 파일)
        self.load_id = 0                    # load() 마다 1씩 늘어난다(캐시 컨트롤러가 열린 것이 바뀌었는지 알아본다)
        self._fallback_src: Path | None = None  # mpv 가 열다 실패하면 폴백 디코드할 원본
        self._native: tuple[int, int] | None = None  # GL 한계를 넘어 줄여서 읽는 중일 때 원본 해상도
        self._force = False
        self._seeking = 0.0                 # 마지막 탐색을 보낸 시각. 탐색 중엔 time-pos 가 목표값부터 보인다
        self._seek_done = 0.0
        self._seek_rendered = True          # 탐색 뒤 첫 그림이 그려졌는가(restart 를 받으면 False 로)
        self._step_q: queue.Queue[int] = queue.Queue()  # 아직 보내지 않은 프레임 스텝(±1)
        self._step_th: threading.Thread | None = None
        self._goal: int | None = None       # 시퀀스 프레임 이동의 목표. 비교에서 짧은 쪽이 끝에 머문 동안은 범위 밖일 수 있다
        self.m.event_callback("end-file")(self._on_end_file)
        self.m.event_callback("playback-restart")(self._on_restart)
        self.subs = subtitles.Session(self)
        self.sub_second = False
        self.sub_lift = 0.0      # 떠 있는 조작 막대를 피하려 잠깐 올리는 양(화면 높이 %). 사용자가 정한 위치 값은 그대로
        self._ass_forced = subtitles.PREFS["ass_force"]

    def _view_props(self) -> dict:
        """지금 설정 + 이 재생기에만 잠깐 더한 올림(주 자막만. 위쪽 보조 자막은 그대로)"""
        props = subtitles.view_props(self.sub_second)
        props["sub-pos"] = max(0, round(props["sub-pos"] - self.sub_lift))
        return props

    def set_sub_lift(self, lift: float):
        if abs(lift - self.sub_lift) < 0.5:     # 같은 값이면 다시 그리지 않는다
            return
        self.sub_lift = lift
        self.m["sub-pos"] = self._view_props()["sub-pos"]
        if self.paused:
            self._force = True
            self._signal()

    def _on_restart(self, _event):
        """탐색이 끝났다. libmpv 는 가끔(느린 4K 시퀀스) 탐색 뒤 새 프레임을 알리는 콜백을 빼먹어 이전 그림이 남는다
        -> 한 번 더 그리게 한다(그릴 새 프레임이 없으면 같은 그림을 다시 그릴 뿐)."""
        self._force = True
        self._seek_rendered = False  # 탐색 뒤 첫 그림이 실제로 그려질 때까지 스텝을 미룬다
        self._signal()

    def _on_end_file(self, event):
        src, self._fallback_src = self._fallback_src, None
        if event.as_dict().get("reason") not in (b"error", "error"):
            return
        alt = decoders.fallback_decode(src) if src is not None else None
        if alt is not None:
            self.m.loadfile(str(alt))
            self._pending = True
        else:
            self.failed = True

    # ---- 렌더 ----
    def create_render(self, get_proc_address):
        """get_proc_address(name:bytes) -> int. GL 컨텍스트가 current 여야 한다."""
        self._gpa = mpv.MpvGlGetProcAddressFn(lambda _ud, name: get_proc_address(name))
        self.ctx = mpv.MpvRenderContext(self._mpv, "opengl", opengl_init_params={"get_proc_address": self._gpa})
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
        if not self._seek_rendered:
            self._seek_rendered = True
            self._seeking = 0.0
            self._seek_done = time.monotonic()
        self.ctx.render(opengl_fbo={"w": w, "h": h, "fbo": fbo, "internal_format": internal_format}, flip_y=False,
                        block_for_target_time=False)  # True(기본)면 render 가 프레임 표시 시각까지 GUI 스레드를 막는다

    def free(self):
        """GL 컨텍스트가 current 인 상태에서."""
        if self.ctx:
            self.ctx.free()
            self.ctx = None
        self._step_q.put(0)
        self.subs.close()
        self.m.close()
        self._mpv.terminate()

    # ---- 불러오기 ----
    def load(self, source, fps: float = DEFAULT_FPS):
        """파일 경로(str/Path) 또는 Sequence. 불러온 뒤 정지 상태."""
        video = None if isinstance(source, Sequence) or classify(source) != "video" else Path(source)
        self.subs.open(video)          # 옛 파일의 자막 작업을 끊고, 영상이면 옆의 자막을 뒤에서 찾아 붙인다
        self.m["sid"] = "auto"         # 앞 파일에서 고른 트랙 번호·「끔」·시간 맞추기가 새 파일에 남지 않게
        self.m["secondary-sid"] = "no"
        self.sub_second = False        # 보조 자막을 골라 둔 상태(주 자막과 안 겹치게 위치를 잡는 데 씀)
        self.m["sub-delay"] = subtitles.delay_for(video) if video else 0.0
        self.m["secondary-sub-delay"] = subtitles.delay_for(video, True) if video else 0.0
        for k, v in self._view_props().items():   # 보조 자막 때문에 올렸던 위치 등을 지금 설정으로
            self.m[k] = v
        self.m.reset_file()
        self.m.pause = True
        self.load_id += 1
        self._goal = None
        self.failed = False
        self._orig_list = self._cache_native = None
        self._apply_opts({"framedrop": framedrop_value(FRAME_ALL["seq" if isinstance(source, Sequence) else "video"])})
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
            self._seq_list = self._orig_list = lst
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

    @property
    def kind(self) -> str:
        return "seq" if isinstance(self.source, Sequence) else "video"

    def set_all_frames(self, on: bool):
        """지금 열린 것에 바로: 모든 프레임(framedrop=no) / 실시간(vo)"""
        self._apply_opts({"framedrop": framedrop_value(on)})

    def reload_fps(self, fps: float) -> bool:
        """열린 시퀀스의 fps 만 바꿔 같은 프레임에서 다시 연다. 재생 중이면 멈추지 않고 이어 간다(재생·일시정지 상태 그대로)."""
        return self._reopen(float(fps), self._seq_list)

    def _reopen(self, fps: float, lst: Path | None) -> bool:
        """목록(lst)·fps 로 같은 프레임에서 다시 연다(fps 바꾸기, 캐시 교체 공용).
        mf-fps 는 파일을 열 때만 읽혀서(실행 중 set 은 무시됨, 실측) loadfile 의 파일별 옵션으로 mf-fps·start 를 함께 준다
        -> 목록 다시 쓰기·pause 토글·탐색이 없이 한 번의 loadfile. 표시용 속성은 새 값으로 미리 채워 두어 그 사이 프레임·시간이 튀지 않게 한다."""
        if not isinstance(self.source, Sequence) or lst is None:
            return False
        fr = self.target_frame          # 프레임 이동이 도는 중이면 그 목표에서 다시 연다
        keep = {k: self.m._c.get(k) for k in ("dwidth", "dheight", "video-params", "file-size", "track-list")}
        self.m.reset_file()
        self.m._c.update({k: v for k, v in keep.items() if v is not None})
        start = max(0.0, fr - 0.25) / fps if fr else 0.0
        self.m._c["time-pos"] = start
        self.m._c["duration"] = self._seq_len / fps
        self.m._c["container-fps"] = fps
        self.m._tp.clear()
        self._reload_until, self._reload_tp = time.monotonic() + 1.0, start
        self._seq_fps = fps
        self.m["mf-fps"] = fps
        self.m.loadfile(f"mf://@{lst}", f"mf-fps={fps},start={start:.6f}")
        self._pending = True
        return True

    @property
    def cache_view(self) -> bool:
        """지금 캐시 파일을 보고 있는가"""
        return self._orig_list is not None and self._seq_list != self._orig_list

    def swap_list(self, lst: Path, native: tuple[int, int] | None = None) -> bool:
        """프레임 목록을 lst(캐시 목록, 원본과 프레임 수가 같음)로 바꾼다. 같은 프레임·재생 상태·fps 유지.
        native: 줄여 만든 캐시이면 원본 해상도(화면 배율·픽셀 좌표는 원본 기준으로 둔다)."""
        if not isinstance(self.source, Sequence) or self._seq_list is None:
            return False
        self._seq_list = Path(lst)
        self._cache_native = native
        return self._reopen(self._seq_fps, self._seq_list)

    def use_original(self) -> bool:
        """원본 파일 목록으로 되돌린다."""
        if self._orig_list is None or not self.cache_view:
            return False
        self._seq_list = self._orig_list
        return self._reopen(self._seq_fps, self._seq_list)

    def _apply_opts(self, opts: dict):
        for k, v in opts.items():
            if k.replace("-", "_") not in self._user_opts:  # ONEVIEW_MPVOPTS 로 직접 정한 값이 우선(측정용)
                self.m[k] = v

    def cap_size(self, limit: int) -> bool:
        """원본 한 변이 GL 텍스처 한계(limit)를 넘으면 mpv 가 올리기 전에 줄여 읽게 한다(안 그러면 검은/깨진 화면).
        줄였으면 True. 원본 해상도는 native_size 로 계속 알 수 있다."""
        w, h = self.size
        if self._native is not None or max(w, h) <= limit:
            return False
        self._native = (w, h)
        k = limit / max(w, h)
        nw, nh = max(2, int(w * k) & ~1), max(2, int(h * k) & ~1)
        if self._turned:
            nw, nh = nh, nw      # 필터는 돌리기 전 그림에 걸린다
        self.m.vf = f"scale=w={nw}:h={nh}:flags=area"
        return True

    @property
    def native_size(self) -> tuple[int, int]:
        """원본 표시 해상도(한계 때문에 줄여 읽는 중이어도 원본 값)"""
        n = self._cache_native
        if n is not None and not self.cache_view and self.size in (n, n[::-1]):   # 회전 정보가 있는 원본은 n 과 가로세로가 반대
            self._cache_native = n = None      # 원본으로 돌아간 뒤 실제 크기가 따라잡으면 해제(그 사이 줄어든 옛 크기로 화면이 흔들리지 않게)
        return self._native or n or self.size

    def stop(self):
        self.subs.close()
        self.m.reset_file()
        self.m.command("stop")
        self.source = None

    # ---- 재생 ----
    def play(self):
        self._goal = None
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

    @property
    def seekable(self) -> bool:
        """그림이 있거나(has_media), 그림 없이 소리만이라도 길이를 아는 상태"""
        return self.has_media or (self.source is not None and self.duration > 0)

    @property
    def audio_only(self) -> bool:
        """영상 트랙이 없는 소스(앨범 그림 트랙은 영상이 아님 — 표시층이 그린다). 트랙 목록이 오기 전에는 확장자로 판단한다."""
        if not isinstance(self.source, Path) or self.size != (0, 0):
            return False
        try:
            kinds = {t.get("type") for t in (self.m.track_list or []) if not t.get("albumart")}
        except Exception:  # noqa: BLE001
            kinds = set()
        if kinds:
            return "audio" in kinds and "video" not in kinds
        return classify(self.source) == "audio"

    def seek(self, seconds: float):
        """절대 위치(초)로 정확히 이동."""
        self._goal = None
        if self.seekable:
            self._seeking = time.monotonic()
            self.m.command_async("seek", max(0.0, float(seconds)), "absolute+exact")

    def seek_fast(self, seconds: float):
        """키프레임 탐색(부정확하지만 빠름) — 타임라인을 끄는 동안 쓴다."""
        self._goal = None
        if self.seekable:
            self._seeking = time.monotonic()
            self.m.command_async("seek", max(0.0, float(seconds)), "absolute+keyframes")

    def seek_frame(self, n: int):
        # mpv 의 정확 탐색은 프레임 사이 시각이면 다음 프레임을 보여 준다 -> n 프레임 직전으로 겨냥
        n = max(0, int(n))
        self.seek(max(0.0, n - 0.25) / self.fps)

    @property
    def step_pos(self) -> int:
        """프레임 이동의 기준: 보낸 목표가 있으면 그것(화면이 아직 못 따라와도 누른 횟수를 잃지 않게), 없으면 지금 프레임"""
        return self._goal if self._goal is not None else self.frame

    @property
    def target_frame(self) -> int:
        return max(0, min(self.frame_count - 1, self.step_pos))

    def goto(self, n: int):
        """시퀀스 프레임 이동. mpv 는 밀린 절대 탐색 중 마지막 것만 남기므로 연타해도 뒤처지지 않는다.
        모든 프레임이 키프레임이라 키프레임 탐색 한 번(프레임 안쪽 시각 -> 내림)이면 정확히 닿는다."""
        self.seek_fast((max(0, min(self.frame_count - 1, n)) + 0.25) / self.fps)
        self._goal = n

    def step(self, delta: int):
        """프레임 스텝(영상). mpv 는 앞 스텝이 끝나기 전(또는 탐색 결과가 그려지기 전)에 온 스텝을 버린다. 예전엔 호출 사이의 동기
        속성 읽기가 우연히 간격을 벌렸다 -> 작업 스레드가 스텝을 한 번에 하나씩, 그림이 그려진 뒤 다음을 보낸다(GUI 는 안 기다림)."""
        if delta == 0:
            return
        if self._step_th is None:
            self._step_th = threading.Thread(target=self._step_loop, daemon=True)
            self._step_th.start()
        self._step_q.put(1 if delta > 0 else -1)

    def _step_loop(self):
        while True:
            d = self._step_q.get()
            if d == 0:
                return
            try:
                t0 = time.monotonic()
                while self._seeking and time.monotonic() - self._seeking < 1.5 and time.monotonic() - t0 < 1.5:
                    time.sleep(0.004)
                time.sleep(max(0.0, self._seek_done + 0.05 - time.monotonic()))  # 탐색이 막 끝났으면 코어가 가라앉길 잠깐
                if d < 0 and self._back_by_seek():
                    continue
                for _try in range(2):
                    before = self._mpv.estimated_frame_number  # 동기 읽기: 이 스레드는 코어를 기다려도 된다
                    self._mpv.command("frame-step" if d > 0 else "frame-back-step")  # 이 스레드에서만 동기 호출
                    t1 = time.monotonic()
                    now = before
                    while time.monotonic() - t1 < 0.3 and now == before:  # 스텝이 먹혔는지(프레임 번호가 움직임) 확인
                        time.sleep(0.003)
                        now = self._mpv.estimated_frame_number
                    if now != before or (d < 0 and not before) or self._mpv.eof_reached:
                        break  # 안 움직였는데 처음/끝이 아니면 mpv 가 스텝을 삼킨 것 -> 한 번 더
            except Exception:
                pass

    def _back_by_seek(self) -> bool:
        """뒤로 한 프레임: mpv frame-back-step 은 매번 약 250ms 의 고정 지연 + 키프레임부터 다시 디코드한다(실측 1080p 250~490ms).
        직전 프레임 시각으로의 정확 탐색(hr-seek)은 같은 프레임에 닿으면서 디코드만 든다(1080p 올인트라 17ms, GOP30 26ms).
        영상(시퀀스·이미지 아님)일 때만. 처리했으면 True."""
        if isinstance(self.source, Sequence) or self.duration <= 0:
            return False
        n = self.frame - 1
        if n < 0:
            return True      # 첫 프레임 — 더 갈 곳 없음
        self.seek_frame(n)
        return True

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
        # selected = 주 트랙으로 골라짐. 보조 자막으로 골라진 것은 secondary(mpv main-selection 1)
        return [{"id": t.get("id"), "title": t.get("title") or "", "lang": t.get("lang") or "",
                 "selected": bool(t.get("selected")) and t.get("main-selection") != 1,
                 "secondary": bool(t.get("selected")) and t.get("main-selection") == 1,
                 "external": bool(t.get("external"))}
                for t in tl if t.get("type") == kind]

    def select_track(self, kind: str, tid):
        """tid=None 이면 끔"""
        prop = "aid" if kind == "audio" else "sid"
        if kind == "sub" and tid is not None and any(t["secondary"] and t["id"] == tid for t in self.tracks("sub")):
            self.m["secondary-sid"] = "no"      # 보조로 쓰던 트랙을 주 자막으로 옮긴다
            self.sub_second = False
        self.m[prop] = tid if tid is not None else "no"

    def add_subtitle(self, path) -> None:
        """영상에 자막 파일을 붙이고 고른다(인코딩 변환·SMI 는 subtitles 가, 작업 스레드에서)"""
        self.subs.add(path)

    def set_sub_tracks(self, primary, secondary=None):
        """주·보조 자막을 함께(트랙 번호 또는 자막 파일 경로, None = 끔). 파일 붙이기는 뒤에서 한다."""
        self.subs.pair(primary, secondary)

    def select_pair(self, primary: int | None, secondary: int | None):
        """이미 붙은 트랙 번호로 바로 고른다"""
        self.sub_second = secondary is not None and secondary != primary
        self.m["secondary-sid"] = "no"          # 같은 트랙을 맞바꿀 때 거절되지 않게 먼저 비운다
        self.m["sid"] = primary if primary is not None else "no"
        if self.sub_second:
            self.m["secondary-sid"] = secondary
        self.apply_sub_prefs()

    def apply_sub_prefs(self):
        """보기 설정과 이 파일의 시간 맞추기를 지금 재생에 반영"""
        for k, v in self._view_props().items():
            self.m[k] = v
        if self._ass_forced and not subtitles.PREFS["ass_force"]:
            # mpv 0.41: 「원래 꾸밈 무시」를 끄면 ASS 가 안 그려진다 -> 트랙을 다시 골라 원래 꾸밈으로 읽힌다
            for t in self.tracks("sub"):
                if t["selected"] or t["secondary"]:
                    prop = "secondary-sid" if t["secondary"] else "sid"
                    self.m[prop] = "no"
                    self.m[prop] = t["id"]
        self._ass_forced = subtitles.PREFS["ass_force"]
        video = self.subs.video
        self.m["sub-delay"] = subtitles.delay_for(video) if video else 0.0
        self.m["secondary-sub-delay"] = subtitles.delay_for(video, True) if video else 0.0
        if self.paused:
            self._force = True
            self._signal()

    # ---- 속성 ----
    @property
    def sub_shown(self) -> bool:
        """지금 화면에 자막 트랙이 그려지는 중인가(캔버스가 작은 영상의 그림 크기를 정할 때 본다)"""
        return (subtitles.PREFS["on"] and self.subs.video is not None
                and any(t["selected"] or t["secondary"] for t in self.tracks("sub")))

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
        if not w or not h:
            return (0, 0)
        return (int(h), int(w)) if self._turned else (int(w), int(h))

    @property
    def _turned(self) -> bool:
        """파일의 회전 정보가 90·270도인가. mpv 의 dwidth·dheight 는 돌리기 전 크기이고 돌리기는 렌더러가 한다."""
        try:
            return (self.m.video_params or {}).get("rotate", 0) % 180 == 90
        except Exception:
            return False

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
    def is_still(self) -> bool:
        """정지 이미지 한 장: 시간이 없어 끝나지 않는다(움직이는 gif/webp/apng 은 duration 이 있어 제외)"""
        return (self.source is not None and not isinstance(self.source, Sequence)
                and self.source.suffix.lower().lstrip(".") in IMAGE_EXT and self.duration <= 0)

    @property
    def time_pos(self) -> float:
        t = self.m.time_pos
        if t is None and time.monotonic() < self._reload_until:
            return self._reload_tp
        return float(t) if t is not None else 0.0

    @property
    def frame_count(self) -> int:
        if self._seq_len:
            return self._seq_len
        return max(1, round(self.duration * self.fps)) if self.duration else 1

    @property
    def frame(self) -> int:
        """현재 프레임 번호(0 기준). mpv 의 estimated-frame-number."""
        # estimated-frame-number 는 탐색 뒤 변경 알림이 안 와서 캐시할 수 없다 -> 알림이 오는 time-pos 로 계산
        return int(round(self.time_pos * self.fps))

    @property
    def measured_fps(self) -> float | None:
        """실제로 재생이 따라가는 속도(프레임/초). 최근 1초 창의 time-pos 진행 / 실제 흐른 시간 x 미디어 fps.
        정지 중이면 0.0, 표본이 모자라면(재생 시작 직후·탐색 직후) None. 배속이면 그만큼 크게 나온다(=초당 소화한 프레임 수)."""
        if self.paused:
            return 0.0
        now = time.monotonic()
        win = [s for s in tuple(self.m._tp) if now - s[0] <= 1.0]
        k = len(win) - 1  # 탐색·반복으로 time-pos 가 뒤로/크게 튄 곳 이후만 쓴다
        while k > 0 and 0.0 <= win[k][1] - win[k - 1][1] <= 0.5:
            k -= 1
        win = win[k:]
        if len(win) < 2:
            return None
        (t0, p0), (t1, p1) = win[0], win[-1]
        if now - t1 > 0.25:  # 프레임이 한동안 안 나오면 그 정체도 속도에 반영
            t1 = now
        return max(0.0, (p1 - p0) / (t1 - t0) * self.fps) if t1 > t0 else None

    @property
    def dropped_frames(self) -> int:
        """이번 파일에서 버려진 프레임 수(디코더 드롭 + 표시 드롭). 속성은 mpv 알림 캐시에서 읽는다."""
        return int(self.m.frame_drop_count or 0) + int(self.m.decoder_frame_drop_count or 0)

    @property
    def delayed_frames(self) -> int:
        """표시가 늦어진 프레임 수(vo-delayed-frame-count)"""
        return int(self.m.vo_delayed_frame_count or 0)

    @property
    def eof(self) -> bool:
        return bool(self.m.eof_reached)

    @property
    def title(self) -> str:
        if isinstance(self.source, Sequence):
            return self.source.label
        return disp(self.source.name) if self.source else ""
