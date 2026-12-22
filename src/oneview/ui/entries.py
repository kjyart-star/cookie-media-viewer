"""폴더 목록 항목: 파일 하나 또는 시퀀스 하나(한 줄로 묶음)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..media import Sequence, classify, disp, group_sequences, natural_key


def seq_label(seq: Sequence) -> str:
    """이름.[0001-0120].exr (자릿수 유지)"""
    w = seq.padding or 0
    return disp(f"{seq.prefix}{seq.sep}[{seq.first:0{w}d}-{seq.last:0{w}d}]{seq.ext}")


def seq_key(seq: Sequence) -> tuple:
    return (str(seq.folder), seq.prefix, seq.sep, seq.ext.lower(), seq.padding)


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


def list_entries(folder) -> list[Entry]:
    """폴더의 미디어를 자연 정렬로 나열하되 시퀀스는 한 항목으로 묶는다."""
    folder = Path(folder)
    try:
        files = sorted((e for e in folder.iterdir() if e.is_file() and classify(e) != "unknown"),
                       key=lambda e: (natural_key(e.stem), e.suffix.lower()))
    except OSError:
        return []
    # 시퀀스는 폴더를 한 번만 훑어 묶는다(파일마다 detect_sequence 로 폴더를 다시 읽으면 O(N²))
    seqs, _single = group_sequences(folder, [f.name for f in files if classify(f) == "image"])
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
