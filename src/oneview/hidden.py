"""숨김 판정(썸네일 격자·폴더 사이드바·뷰어 목록·이름 바꾸기가 같이 쓴다).

숨김 = 이름이 점(.)으로 시작 / macOS UF_HIDDEN(chflags hidden) / 윈도우 숨김 특성. 「숨김 보기」를 켜면 보인다.
부산물 = macOS `._이름`(AppleDouble) / 윈도우 시스템+숨김($RECYCLE.BIN 등). 켜도 보이지 않는다.
stat 결과는 부른 쪽이 이미 얻은 것을 넘긴다(여기서는 디스크를 읽지 않는다)."""
from __future__ import annotations

import stat

_UF_HIDDEN = getattr(stat, "UF_HIDDEN", 0x8000)
_WIN_HIDDEN, _WIN_SYSTEM = 0x2, 0x4


def is_junk(name: str, st=None) -> bool:
    both = _WIN_HIDDEN | _WIN_SYSTEM
    return name.startswith("._") or getattr(st, "st_file_attributes", 0) & both == both


def is_hidden(name: str, st=None) -> bool:
    return (name.startswith(".") or bool(getattr(st, "st_flags", 0) & _UF_HIDDEN)
            or bool(getattr(st, "st_file_attributes", 0) & _WIN_HIDDEN))


def skip_name(name: str, show: bool) -> bool:
    """이름만으로 뺄 수 있는 것(stat 하기 전에 거른다)"""
    return name.startswith("._") or (not show and name.startswith("."))


def check(entry, st, show: bool) -> bool | None:
    """os.DirEntry 와 그 stat() → 목록에서 뺄 것이면 None, 아니면 숨김 여부(흐리게 그리기).
    링크 자체에 숨김 표시가 있는 경우(맥 /tmp 등)만 lstat 를 한 번 더 한다."""
    name = entry.name
    if is_junk(name, st):
        return None
    hid = is_hidden(name, st) or (entry.is_symlink() and is_hidden(name, entry.stat(follow_symlinks=False)))
    return None if hid and not show else hid
