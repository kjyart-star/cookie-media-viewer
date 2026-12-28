"""미디어 분류, 시퀀스 인식, 이웃 파일. Qt·mpv 의존 없음."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from .model3d import MODEL_EXT

VIDEO_EXT = frozenset(
    "mp4 m4v mov mkv webm avi wmv flv ts m2ts mts mpg mpeg vob ogv 3gp mxf f4v rm rmvb asf divx y4m".split()
)
IMAGE_EXT = frozenset(
    "jpg jpeg png gif webp bmp tif tiff tga exr hdr dpx cin psd psb avif heic heif jxl jp2 j2k "
    "pbm pgm ppm pnm pfm sgi ico svg cr2 cr3 nef arw dng raf orf rw2 pef srw".split()
)
AUDIO_EXT = frozenset("mp3 wav flac m4a aac ogg opus".split())

MIN_SEQUENCE = 3
_SEQ_RE = re.compile(r"^(?P<prefix>.*?)(?P<sep>[._-]?)(?P<num>\d+)$")


def classify(path) -> str:
    """'video' | 'image' | 'audio' | 'model'(3D) | 'unknown'"""
    ext = Path(path).suffix.lower().lstrip(".")
    if ext in VIDEO_EXT:
        return "video"
    if ext in IMAGE_EXT:
        return "image"
    if ext in AUDIO_EXT:
        return "audio"
    if ext in MODEL_EXT:
        return "model"
    return "unknown"


def disp(name) -> str:
    """화면 표시용 이름(NFC). 맥은 파일명을 자모 분리(NFD)로 줄 수 있다. 파일을 여는 경로에는 쓰지 않는다."""
    return unicodedata.normalize("NFC", str(name))


def natural_key(name: str):
    name = unicodedata.normalize("NFC", name)
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


@dataclass
class Sequence:
    folder: Path
    prefix: str
    sep: str
    ext: str  # 점 포함, 원본 대소문자
    padding: int  # 0 이면 자릿수 가변
    numbers: list[int] = field(default_factory=list)  # 실제 존재하는 번호(오름차순)
    files: dict[int, str] = field(default_factory=dict)  # 번호 -> 실제 파일 이름(확장자 대소문자가 섞여도 그대로 연다)

    @property
    def first(self) -> int:
        return self.numbers[0]

    @property
    def last(self) -> int:
        return self.numbers[-1]

    @property
    def count(self) -> int:
        return len(self.numbers)

    @property
    def length(self) -> int:
        """누락 포함 전체 프레임 수"""
        return self.last - self.first + 1

    @property
    def missing_count(self) -> int:
        return self.length - self.count

    @property
    def missing(self) -> list[int]:
        have = set(self.numbers)
        return [n for n in range(self.first, self.last + 1) if n not in have]

    def path_for(self, number: int) -> Path:
        if number in self.files:
            return self.folder / self.files[number]
        num = f"{number:0{self.padding}d}" if self.padding else str(number)
        return self.folder / f"{self.prefix}{self.sep}{num}{self.ext}"

    def start_index_of(self, path) -> int:
        """주어진 프레임 파일의 0 기준 프레임 인덱스"""
        m = _SEQ_RE.match(Path(path).stem)
        return int(m["num"]) - self.first if m else 0

    def frame_files(self) -> list[Path]:
        """프레임 인덱스 순서의 파일 목록. 누락 프레임은 직전 프레임 파일로 채운다."""
        have = set(self.numbers)
        out: list[Path] = []
        prev = self.path_for(self.first)
        for n in range(self.first, self.last + 1):
            if n in have:
                prev = self.path_for(n)
            out.append(prev)
        return out

    @property
    def label(self) -> str:
        return disp(f"{self.prefix}{self.sep}[{self.first}-{self.last}]{self.ext}")


def group_sequences(folder, names) -> tuple[list[tuple[Sequence, list[str]]], list[str]]:
    """이미지 파일 이름들을 시퀀스로 묶는 단일 규칙(detect_sequence·썸네일 브라우저 공통).
    이름 + 구분자 + 숫자 + 확장자, 확장자는 대소문자 무시, 앞에 0 이 붙은 번호는 그 자릿수끼리만(0 패딩),
    같은 자릿수의 0 없는 번호(08 09 10 의 10)도 그 묶음에 든다. 3장 미만은 낱장.
    반환: ([(Sequence, 멤버 이름들(번호순))], 낱장 이름들)"""
    folder = Path(folder)
    parsed = []
    for name in names:
        p = Path(name)
        m = _SEQ_RE.match(p.stem)
        if m:
            parsed.append((name, m["prefix"], m["sep"], m["num"], p.suffix))
    widths: dict[tuple, set] = {}
    for _n, pre, sep, num, ext in parsed:
        if num.startswith("0") and len(num) > 1:
            widths.setdefault((pre, sep, ext.lower()), set()).add(len(num))
    groups: dict[tuple, list] = {}
    for name, pre, sep, num, ext in parsed:
        k = (pre, sep, ext.lower())
        padded = (num.startswith("0") and len(num) > 1) or len(num) in widths.get(k, ())
        groups.setdefault(k + (len(num) if padded else 0,), []).append((int(num), name, ext))
    seqs: list[tuple[Sequence, list[str]]] = []
    used: set[str] = set()
    for (pre, sep, _e, padding), lst in groups.items():
        lst.sort(key=lambda t: t[0])
        nums = sorted({t[0] for t in lst})
        if len(nums) < MIN_SEQUENCE:
            continue
        seqs.append((Sequence(folder, pre, sep, lst[0][2], padding, nums, {t[0]: t[1] for t in lst}),
                     [t[1] for t in lst]))
        used.update(t[1] for t in lst)
    return seqs, [n for n in names if n not in used]


def detect_sequence(path) -> Sequence | None:
    """파일이 같은 폴더의 3장 이상 이어지는 번호 파일의 일부면 Sequence, 아니면 None."""
    p = Path(path)
    if classify(p) != "image":
        return None
    try:
        names = [e.name for e in p.parent.iterdir() if classify(e) == "image"]
    except OSError:
        return None
    if p.name not in names:
        names.append(p.name)
    seqs, _ = group_sequences(p.parent, names)
    for seq, members in seqs:
        if p.name in members:
            return seq
    return None


def neighbors(path) -> tuple[list[Path], int]:
    """같은 폴더의 미디어 파일(자연 정렬)과 path 의 위치."""
    p = Path(path)
    files = sorted(
        (e for e in p.parent.iterdir() if e.is_file() and classify(e) != "unknown"),
        key=lambda e: (natural_key(e.stem), e.suffix.lower()),
    )
    idx = next((i for i, f in enumerate(files) if f.name == p.name), -1)
    return files, idx


def step_neighbor(path, delta: int) -> Path | None:
    """폴더의 이전(-1)/다음(+1) 파일. 처음과 끝은 순환."""
    files, idx = neighbors(path)
    if not files or idx < 0:
        return None
    return files[(idx + delta) % len(files)]
