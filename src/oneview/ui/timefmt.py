"""시간·프레임 표시 문자열. Qt 의존 없음(점검 스크립트가 형식별로 직접 검증한다).
프레임 번호는 영상이 1부터, 시퀀스는 파일의 실제 번호(예: 1001 시작)와 몇 번째인지(괄호)를 함께 보인다."""
from __future__ import annotations

from . import theme

FORMATS = ("time_frame", "time", "frame", "tc_frame")
DASH = "—"


def fmt_time(sec: float) -> str:
    """초 -> HH:MM:SS.mmm"""
    ms = max(0, round(sec * 1000))
    s, ms = divmod(ms, 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def frame_text(fr: int, first: int | None) -> str:
    """fr = 0 기준 프레임. first 가 있으면 시퀀스(실제 파일 번호 + 몇 번째)"""
    return f"{first + fr} ({fr + 1})" if first is not None else str(fr + 1)


def _join(fmt: str, time: str, tc: str, frame: str) -> str:
    if fmt == "time":
        return time
    if fmt == "frame":
        return frame
    if fmt == "tc_frame":
        return f"{tc}  {frame}"
    return f"{time}  {frame}"


def position(fr: int, n: int, fps: float, first: int | None, fmt: str, remaining: bool = False) -> tuple[str, str]:
    """(현재 위치 글, 전체 길이 글). remaining 이면 현재 위치를 「앞으로 남은」 값(음수 표기)으로."""
    fps = fps or 24.0
    if n <= 0:
        return DASH, DASH
    fr = max(0, min(fr, n - 1))
    if remaining:
        left = n - 1 - fr  # 지금 프레임 뒤에 남은 프레임 수
        cur = _join(fmt, "-" + fmt_time(left / fps), "-" + theme.fmt_tc(left, fps), f"-{left}")
    else:
        cur = _join(fmt, fmt_time(fr / fps), theme.fmt_tc(fr, fps), frame_text(fr, first))
    last = first + n - 1 if first is not None else n
    tot_frame = f"{last} ({n})" if first is not None else str(n)
    tot = _join(fmt, fmt_time(n / fps), theme.fmt_tc(n, fps), tot_frame)
    return cur, tot


def hover(fr: int, n: int, fps: float, first: int | None) -> tuple[str, str, str]:
    """타임라인 위 한 지점: (시간, 타임코드, 프레임)"""
    fps = fps or 24.0
    fr = max(0, min(fr, max(0, n - 1)))
    return fmt_time(fr / fps), theme.fmt_tc(fr, fps), frame_text(fr, first)


def fps_text(target: float, measured: float | None = None, playing: bool = False) -> tuple[str, str, str]:
    """상태줄 fps 칸의 재료: ("live", 목표, 실제) = 재생 중 측정값이 있을 때(「목표 24 / 실제 23.9fps」), 아니면 ("target", 목표, "")."""
    t = f"{target:g}"
    if playing and measured is not None and measured > 0:
        return "live", t, f"{measured:.1f}"
    return "target", t, ""


def seq_summary(first: int, last: int, count: int, fps: float, padding: int = 0) -> tuple[str, str, int, str]:
    """상태줄 시퀀스 요약의 재료: (시작 번호 글, 끝 번호 글, 장수, fps 글). 자릿수(padding)를 지킨다."""
    w = padding or 0
    return f"{first:0{w}d}", f"{last:0{w}d}", count, f"{fps:g}"


def sample(fmt: str, seq: bool) -> str:
    """이 형식에서 가장 길 수 있는 글(라벨 폭 계산용)"""
    f = "0000000 (00000)" if seq else "0000000"
    return _join(fmt, "-00:00:00.000", "-00:00:00:00", f)


_FRAME_RE = None


def parse_position(text: str, fps: float, first: int | None = None):
    """「위치로 가기」 입력 -> ('time', 초) | ('frame', 0 기준 프레임 번호) | None(읽을 수 없음).
    시간: 83.5 · 1:23.5 · 01:02:03.250 / 프레임: f120 · 120f · #120 · 프레임 120 (화면에 보이는 번호, 시퀀스는 파일 번호)
    / 타임코드: 00:01:23:12 (콜론 네 개, 마지막이 프레임)"""
    import re

    t = (text or "").strip().lower().replace(",", ".")
    if not t:
        return None
    fps = fps or 24.0
    base = first if first is not None else 1
    m = re.fullmatch(r"(?:f|#|frame\s*|\ud504\ub808\uc784\s*)(\d+)", t) or re.fullmatch(r"(\d+)\s*(?:f|\ud504\ub808\uc784)", t)
    if m:
        return "frame", max(0, int(m.group(1)) - base)
    parts = t.split(":")
    try:
        if len(parts) == 4:
            h, mi, s, f = (int(x) for x in parts)
            return "frame", ((h * 60 + mi) * 60 + s) * max(1, round(fps)) + f
        if 1 <= len(parts) <= 3:
            vals = [float(x) for x in parts]
            sec = 0.0
            for v in vals:
                sec = sec * 60 + v
            return "time", max(0.0, sec)
    except ValueError:
        return None
    return None


def parse_frame(text: str, count: int, first: int | None = None) -> int | None:
    """「프레임으로 가기」 입력 -> 0 기준 프레임 번호(범위 밖·읽을 수 없으면 None).
    숫자 = 화면에 보이는 번호(영상은 1부터, 시퀀스는 파일 번호). 시퀀스에서 파일 번호 범위 밖이지만 1~장수 안이면 몇 번째(인덱스)로 본다.
    `i25` · `(25)` 는 항상 몇 번째(1부터). 앞의 f·# 는 있어도 된다."""
    import re

    t = (text or "").strip().lower().replace(" ", "")
    if not t or count <= 0:
        return None
    m = re.fullmatch(r"(?:i(\d+)|\((\d+)\))", t)
    if m:
        n = int(m.group(1) or m.group(2))
        return n - 1 if 1 <= n <= count else None
    m = re.fullmatch(r"(?:f|#)?(\d+)f?", t)
    if not m:
        return None
    n = int(m.group(1))
    if first is None:
        return n - 1 if 1 <= n <= count else None
    if first <= n < first + count:
        return n - first
    return n - 1 if 1 <= n <= count else None
