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


def sample(fmt: str, seq: bool) -> str:
    """이 형식에서 가장 길 수 있는 글(라벨 폭 계산용)"""
    f = "0000000 (00000)" if seq else "0000000"
    return _join(fmt, "-00:00:00.000", "-00:00:00:00", f)
