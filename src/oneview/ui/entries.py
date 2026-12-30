"""폴더 목록 항목: 파일 하나 또는 시퀀스 하나(한 줄로 묶음)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from ..hidden import check, skip_name
from ..media import Sequence, classify, disp, group_sequences, natural_key


def seq_label(seq: Sequence) -> str:
    """이름.[0001-0120].exr (자릿수 유지)"""
    w = seq.padding or 0
    return disp(f"{seq.prefix}{seq.sep}[{seq.first:0{w}d}-{seq.last:0{w}d}]{seq.ext}")


def seq_key(seq: Sequence) -> tuple:
    return (str(seq.folder), seq.prefix, seq.sep, seq.ext.lower(), seq.padding)


def seq_id(seq: Sequence) -> tuple:
    """폴더 안에서 시퀀스를 가리키는 키(펼침 기억용)"""
    return (seq.prefix, seq.sep, seq.ext.lower(), seq.padding)


def split_sequences(folder, names, group: bool = True, expand=()) -> tuple[list, list[str], dict[str, tuple]]:
    """media.group_sequences 에 폴더별 설정을 반영한다.
    group=False 면 전부 낱장, expand 에 든 시퀀스(seq_id)는 낱장으로 편다.
    반환: (묶인 [(Sequence, 멤버 이름들)], 낱장 이름들, {펼쳐진 낱장 이름: 원래 시퀀스 seq_id})"""
    names = list(names)
    if not group:
        return [], names, {}
    seqs, rest = group_sequences(folder, names)
    ex = set(expand)
    keep, opened = [], {}
    for seq, members in seqs:
        if seq_id(seq) in ex:
            opened.update({m: seq_id(seq) for m in members})
        else:
            keep.append((seq, members))
    if opened:
        rest = list(rest) + [n for n in names if n in opened]
    return keep, rest, opened


# ---- 폴더별 시퀀스 설정(QSettings: seq_group_on = 묶어 보기를 켠 폴더 목록(기본은 낱장), seq_expand = 펼친 시퀀스 목록) ----
_SEP = "\x1f"


def _as_list(v) -> list[str]:
    if v is None or v == "":
        return []
    if isinstance(v, str):
        return [v]
    return [str(x) for x in v]


def _fkey(folder) -> str:
    return str(Path(folder))


class FolderPrefs:
    """폴더별로 시퀀스를 묶을지(group)·어떤 시퀀스를 펼칠지(expand). 읽을 때마다 settings 에서 읽어 브라우저·패널·메인 창이 같은 값을 본다.
    settings 가 None 이면 메모리에만 둔다."""

    def __init__(self, settings=None):
        self.s = settings
        self._mem: dict[str, list[str]] = {}

    def _get(self, key) -> list[str]:
        return _as_list(self.s.value(key) if self.s is not None else self._mem.get(key))

    def _put(self, key, lst: list[str]):
        if self.s is None:
            self._mem[key] = lst
        elif lst:
            self.s.setValue(key, lst)
        else:
            self.s.remove(key)

    def group(self, folder) -> bool:
        return _fkey(folder) in self._get("seq_group_on")

    def set_group(self, folder, on: bool):
        keep = [f for f in self._get("seq_group_on") if f != _fkey(folder)]
        if on:
            keep.append(_fkey(folder))
        self._put("seq_group_on", keep)

    def expand(self, folder) -> frozenset:
        f = _fkey(folder)
        out = set()
        for line in self._get("seq_expand"):
            parts = line.split(_SEP)
            if len(parts) == 5 and parts[0] == f:
                try:
                    out.add((parts[1], parts[2], parts[3], int(parts[4])))
                except ValueError:
                    pass
        return frozenset(out)

    def set_expanded(self, folder, sid: tuple, on: bool):
        line = _SEP.join((_fkey(folder), sid[0], sid[1], sid[2], str(sid[3])))
        cur = [x for x in self._get("seq_expand") if x != line]
        if on:
            cur.append(line)
        self._put("seq_expand", cur)

    def kwargs(self, folder) -> dict:
        """list_entries(folder, **prefs.kwargs(folder))"""
        return {"group": self.group(folder), "expand": self.expand(folder)}


def folder_prefs(settings=None) -> FolderPrefs:
    """메인 창: prefs = folder_prefs(self.cfg); list_entries(p, **prefs.kwargs(p))"""
    return FolderPrefs(settings)


@dataclass
class Entry:
    path: Path               # 파일, 또는 시퀀스의 첫 프레임 파일
    kind: str                # video image audio seq
    seq: Sequence | None = None
    start: int = 0           # 낱장으로 연 파일이 속한 시퀀스일 때 시작 프레임 인덱스

    @property
    def source(self):
        return self.seq if self.seq else self.path

    @property
    def label(self) -> str:
        return seq_label(self.seq) if self.seq else disp(self.path.name)

    def matches(self, source) -> bool:
        if source is None:
            return False
        if isinstance(source, Sequence):
            return self.seq is not None and seq_key(self.seq) == seq_key(source)
        return self.seq is None and Path(source) == self.path


def next_playable(entries: list[Entry], i: int, wrap: bool, skip=()) -> int | None:
    """이어 재생할 다음 위치: entries[i] 가 소리면 다음 소리, 아니면 다음 영상·시퀀스(skip = 열리지 않은 파일 경로).
    wrap 이면 끝에서 처음으로 돌고, 그런 것이 자기뿐이면 i 를 돌려준다. 없으면 None."""
    want = ("audio",) if entries[i].kind == "audio" else ("video", "seq")
    n = len(entries)
    for j in range(i + 1, i + n + 1 if wrap else n):
        e = entries[j % n]
        if e.kind in want and e.path not in skip:
            return j % n
    return None


def _listable(e: os.DirEntry, show: bool) -> bool:
    if classify(e.name) == "unknown" or skip_name(e.name, show):
        return False
    try:
        return e.is_file() and check(e, e.stat(), show) is not None
    except OSError:
        return False


def list_entries(folder, group: bool = True, expand=(), hidden: bool = False, keep=()) -> list[Entry]:
    """폴더의 미디어를 자연 정렬로 나열하되 시퀀스는 한 항목으로 묶는다.
    group=False 면 묶지 않고 전부 낱장, expand 는 낱장으로 펼칠 시퀀스들(seq_id).
    hidden=True 면 숨김 파일도, keep 에 든 이름(지금 보고 있는 것)은 숨김이어도 넣는다."""
    folder = Path(folder)
    keep = frozenset(keep)
    try:
        with os.scandir(folder) as it:
            names = [e.name for e in it if (e.name in keep and classify(e.name) != "unknown") or _listable(e, hidden)]
    except OSError:
        return []
    files = sorted((folder / n for n in names), key=lambda e: (natural_key(e.stem), e.suffix.lower()))
    # 시퀀스는 폴더를 한 번만 훑어 묶는다(파일마다 detect_sequence 로 폴더를 다시 읽으면 O(N²))
    seqs, _single, _opened = split_sequences(folder, [f.name for f in files if classify(f) == "image"], group, expand)
    of = {nm: seq for seq, members in seqs for nm in members}
    out: list[Entry] = []
    consumed: set[Path] = set()
    for f in files:
        if f in consumed:
            continue
        seq = of.get(f.name) if classify(f) == "image" else None
        if seq:
            consumed.update(seq.path_for(n) for n in seq.numbers)
            out.append(Entry(seq.path_for(seq.first), "seq", seq))
        else:
            out.append(Entry(f, classify(f)))
    return out
