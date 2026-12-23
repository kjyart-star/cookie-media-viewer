"""시퀀스 프레임 캐시 컨트롤러: 언제 캐시를 만들지(자동·항상·끔), 용량·해상도 결정, 다 만들어지면 Player 의 프레임 목록을 캐시로 교체,
상태줄·타임라인·화면 표시에 쓸 값. 변환 자체는 seqcache.py. 설계·실측: docs/seq-cache-design.md.

슬롯(Player)마다 상태 하나. 250ms 마다 점검한다(GUI 스레드, 가볍다)."""
from __future__ import annotations

import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

from .. import seqcache
from ..media import Sequence
from ..seqcache import GB, SeqCache
from .i18n import tr
from .settings import as_float

TICK_MS = 250
SLOW_RATIO = 0.90        # 실제 fps 가 목표의 90% 아래로
SLOW_SECS = 1.0          # 1초 넘게 떨어지면 자동 시작
WARMUP_SECS = 1.5        # 재생을 시작·탐색한 직후는 느린 게 정상이라 이 시간 뒤부터 본다
JUMP_FRAMES = 12         # 한 점검(250ms) 사이에 이만큼 넘게 움직이면 탐색(점프)으로 보고 그 위치부터 다시 만든다


class _St:
    """슬롯 하나(Player 하나)의 캐시 상태"""

    def __init__(self, player):
        self.player = player
        self.load_id = player.load_id
        self.cache: SeqCache | None = None
        self.reason = ""            # 캐시를 안 하는/못 하는 이유(상태줄용, 번역된 글)
        self.tried = False          # 이번에 연 시퀀스에서 이미 시작을 시도함(실패해도 다시 안 시도)
        self.manual_off = False     # 사용자가 「캐시로 재생」을 껐다 -> 자동 시작 안 함
        self.use = False            # 캐시를 쓰기로 함(다 만들어지면 교체)
        self.below_since: float | None = None
        self.play_since = 0.0
        self.last_frame = 0
        self.runs_key = None
        self.runs: list[tuple[int, int]] = []


class SeqCacheController(QObject):
    changed = Signal()   # 상태가 바뀜(시작·교체·끔) — 메뉴 체크 갱신용

    def __init__(self, canvas, sync, cfg=None, parent=None):
        super().__init__(parent)
        self.canvas, self.sync = canvas, sync
        self.mode = seqcache.DEFAULT_MODE
        self.limit_gb = 0.0             # 0 = 자동(min(4GB, 빈 공간 30%))
        self.view_original = False      # 캐시가 다 만들어져도 원본을 본다(색·해상도 확인용)
        self.states: dict = {}
        self._clean_done = False
        if cfg is not None:
            self.load(cfg)
        seqcache.cleanup_stale()        # 앱이 죽어 남은 옛 캐시 폴더 청소
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self.tick)
        self._timer.start()

    # ---- 설정 ----
    def load(self, cfg):
        m = str(cfg.value("seq_cache_mode", seqcache.DEFAULT_MODE))
        self.mode = m if m in seqcache.MODES else seqcache.DEFAULT_MODE
        self.limit_gb = max(0.0, as_float(cfg.value("seq_cache_limit_gb"), 0.0))

    def save(self, cfg):
        cfg.setValue("seq_cache_mode", self.mode)
        cfg.setValue("seq_cache_limit_gb", self.limit_gb)

    def set_mode(self, m: str):
        self.mode = m if m in seqcache.MODES else seqcache.DEFAULT_MODE

    def set_limit_gb(self, gb: float):
        self.limit_gb = max(0.0, float(gb))

    def limit_bytes(self) -> int:
        return int(self.limit_gb * GB)

    # ---- 상태 조회 ----
    def _players(self):
        return [(i, p) for i, p in enumerate(self.canvas.players()) if p is not None and isinstance(p.source, Sequence)]

    def state_of(self, p) -> _St | None:
        return self.states.get(p)

    def cache_of(self, p) -> SeqCache | None:
        st = self.states.get(p)
        return st.cache if st else None

    def is_on(self, p) -> bool:
        """「캐시로 재생」이 켜진 상태인가(만드는 중이거나 쓰는 중)"""
        st = self.states.get(p)
        return bool(st and st.use and st.cache is not None)

    def using_cache(self, p) -> bool:
        return bool(p is not None and p.cache_view)

    def badge(self, slot: int) -> str:
        """화면에 얹을 「캐시 1/2」 표시(캐시 화면이 원본과 같지 않을 수 있을 때만): 줄여 만든 캐시, 또는 EXR 캐시"""
        p = self.canvas.player(slot)
        st = self.states.get(p) if p is not None else None
        if st is None or st.cache is None or not p.cache_view:
            return ""
        c = st.cache
        if c.level > 1:
            return tr("cache.badge", res=f"1/{c.level}")
        if c.probe.exr:
            return tr("cache.badge.exr")
        return ""

    def status(self, p) -> tuple[str, str]:
        """상태줄 글과 풍선. 캐시와 무관하면 ('', '')"""
        st = self.states.get(p) if p is not None else None
        if st is None:
            return "", ""
        c = st.cache
        if c is None:
            return (st.reason, tr("st.cache.d")) if st.reason else ("", "")
        done, total, nbytes = c.progress_text_args()
        txt = tr("st.cache", done=done, total=total, res=self.res_text(c.level), size=size_text(nbytes))
        if c.probe.exr and c.clipped:
            txt += " · " + tr("st.cache.clipped")
        if self.view_original and p.source is not None and not p.cache_view:
            txt = tr("st.cache.orig") + " · " + txt
        elif p.cache_view and c.complete:
            txt += " · " + tr("st.cache.using")
        return txt, tr("st.cache.d")

    @staticmethod
    def res_text(level: int) -> str:
        return tr("cache.res.1") if level == 1 else tr("cache.res.n", n=level)

    def timeline_runs(self, p) -> list[tuple[int, int]]:
        """캐시가 만들어진 프레임 구간들 [(시작, 끝)] — 타임라인 막대용. 캐시가 없으면 []"""
        st = self.states.get(p) if p is not None else None
        if st is None or st.cache is None:
            return []
        c = st.cache
        key = (c.done, c.complete)
        if key != st.runs_key:
            st.runs_key = key
            st.runs = _runs(c.done_frames())
        return st.runs

    # ---- 조작 ----
    def toggle(self, p):
        """「캐시로 재생」: 켜면 지금부터 만들어 다 되면 교체, 끄면 만들던 것을 버리고 원본으로"""
        st = self._ensure(p)
        if st is None:
            return
        if st.use or st.cache is not None:
            self._disable(st)
        else:
            st.manual_off = False
            self.start(p, force=True)
        self.changed.emit()

    def start(self, p, force: bool = False) -> bool:
        """캐시 만들기를 시작한다. 못 하면 이유를 st.reason 에 두고 False."""
        st = self._ensure(p)
        if st is None or st.cache is not None:
            return st is not None and st.cache is not None
        st.tried = True
        st.reason = ""
        files = p.source.frame_files()
        pr = seqcache.probe(files[0])
        if not pr.ok:
            st.reason = tr("cache.why.fmt", why=pr.reason)
            return False
        want = p.native_size
        if want != (0, 0) and want != (pr.w, pr.h):
            st.reason = tr("cache.why.dims")
            return False
        root = seqcache.cache_root()
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError:
            st.reason = tr("cache.why.fmt", why=str(root))
            return False
        free = seqcache.free_bytes(root)
        if free < seqcache.MIN_FREE:
            st.reason = tr("cache.why.free", free=size_text(free), need=size_text(seqcache.MIN_FREE))
            return False
        limit = seqcache.effective_limit(self.limit_bytes(), root)
        others = [s for q, s in self.states.items() if q is not p and s.cache is not None]
        n_seq = max(1, len(self._players()))
        budget = min(limit // n_seq, limit - sum(s.cache.planned_bytes for s in others))
        uniq = len(set(files))
        lv = seqcache.pick_level(pr.w, pr.h, pr.deep, uniq, budget)
        if lv is None:
            need = uniq * seqcache.frame_bytes(pr.w, pr.h, seqcache.LEVELS[-1], pr.deep)
            st.reason = tr("cache.why.size", limit=size_text(max(budget, 0)), need=size_text(need))
            return False
        c = SeqCache(files, pr, lv, root)
        st.cache = c
        st.use = True
        st.last_frame = p.frame
        c.start(near=p.frame)
        self.changed.emit()
        return True

    def toggle_original(self):
        """캐시 대신 원본 보기(켜면 캐시를 쓰던 슬롯도 원본으로, 끄면 다 만들어진 캐시로 다시)"""
        self.set_view_original(not self.view_original)

    def set_view_original(self, on: bool):
        self.view_original = bool(on)
        if on:
            for _i, p in self._players():
                if p.cache_view:
                    p.use_original()
        self.changed.emit()

    def _disable(self, st: _St):
        c, st.cache = st.cache, None
        st.use = False
        st.manual_off = True
        if st.player.cache_view:
            st.player.use_original()
        if c is not None:
            self._discard(c)

    @staticmethod
    def _discard(c: SeqCache):
        """멈추고 폴더 지우기를 뒤에서(화면을 막지 않게)"""
        c._stop = True
        threading.Thread(target=c.stop, kwargs={"delete": True}, daemon=True).start()

    def _ensure(self, p) -> _St | None:
        if p is None or not isinstance(p.source, Sequence):
            return None
        st = self.states.get(p)
        if st is None or st.load_id != p.load_id:
            if st is not None:
                self._drop(p)
            st = self.states[p] = _St(p)
        return st

    def _drop(self, p):
        st = self.states.pop(p, None)
        if st is not None and st.cache is not None:
            self._discard(st.cache)

    # ---- 주기 점검 ----
    def tick(self):
        live = {p for _i, p in self._players()}
        for p in list(self.states):                # 닫혔거나 다른 것을 연 슬롯의 캐시는 지운다
            if p not in live or self.states[p].load_id != p.load_id:
                self._drop(p)
        now = time.monotonic()
        for _i, p in self._players():
            st = self._ensure(p)
            if st is None:
                continue
            c = st.cache
            if c is None:
                if not st.tried and not st.manual_off and p.has_media:
                    self._maybe_start(st, p, now)
                continue
            if c.failed:
                st.reason = tr("cache.why.fail", why=c.error)
                st.cache, st.use = None, False
                if p.cache_view:
                    p.use_original()
                self._discard(c)
                self.changed.emit()
                continue
            fr = p.frame
            if abs(fr - st.last_frame) > JUMP_FRAMES and not c.complete:
                c.prioritize(fr)                   # 탐색(점프): 그 위치부터 먼저
            st.last_frame = fr
            if st.use and c.complete and not self.view_original and not p.cache_view:
                native = (c.probe.w, c.probe.h) if c.level > 1 else None
                p.swap_list(c.write_list(c.folder / "list.txt"), native)
                self.changed.emit()

    def _maybe_start(self, st: _St, p, now: float):
        if self.mode == "always":
            self.start(p)
            return
        if self.mode != "auto":
            return
        playing = self.sync.playing and not p.paused
        if not playing:
            st.below_since = None
            st.play_since = 0.0
            return
        if not st.play_since:
            st.play_since = now
        m = p.measured_fps
        target = p.fps * max(0.1, self.sync.speed)
        if m is None or now - st.play_since < WARMUP_SECS or m >= SLOW_RATIO * target:
            st.below_since = None
            return
        if st.below_since is None:
            st.below_since = now
        elif now - st.below_since > SLOW_SECS:
            self.start(p)

    # ---- 종료 ----
    def shutdown(self):
        """앱을 닫을 때: 모든 캐시를 멈추고 폴더를 지운다(동기)"""
        self._timer.stop()
        for p in list(self.states):
            st = self.states.pop(p)
            if st.cache is not None:
                st.cache.stop(delete=True)


def size_text(nbytes: float) -> str:
    """바이트 -> 「1.2GB」/「340MB」"""
    return f"{nbytes / GB:.1f}GB" if nbytes >= 0.1 * GB else f"{nbytes / (1 << 20):.0f}MB"


def _runs(flags) -> list[tuple[int, int]]:
    out, start = [], None
    for i, f in enumerate(flags):
        if f and start is None:
            start = i
        elif not f and start is not None:
            out.append((start, i - 1))
            start = None
    if start is not None:
        out.append((start, len(flags) - 1))
    return out
