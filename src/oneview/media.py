"""미디어 분류, 시퀀스 인식, 이웃 파일. Qt·mpv 의존 없음."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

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
    """'video' | 'image' | 'audio' | 'unknown'"""
    ext = Path(path).suffix.lower().lstrip(".")
    if ext in VIDEO_EXT:
        return "video"
    if ext in IMAGE_EXT:
        return "image"
    if ext in AUDIO_EXT:
        return "audio"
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
    def missing(self) -> list[int]:
        have = set(self.numbers)
        return [n for n in range(self.first, self.last + 1) if n not in have]

    def path_for(self, number: int) -> Path:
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


def detect_sequence(path) -> Sequence | None:
    """파일이 같은 폴더의 3장 이상 이어지는 번호 파일의 일부면 Sequence, 아니면 None."""
    p = Path(path)
    if classify(p) != "image":
        return None
    m = _SEQ_RE.match(p.stem)
    if not m:
        return None
    prefix, sep, num = m["prefix"], m["sep"], m["num"]
    padded = num.startswith("0") and len(num) > 1
    padding = len(num) if padded else 0
    ext = p.suffix
    numbers = []
    try:
        entries = list(p.parent.iterdir())
    except OSError:
        return None
    for e in entries:
        if e.suffix.lower() != ext.lower():
            continue
        mm = _SEQ_RE.match(e.stem)
        if not mm or mm["prefix"] != prefix or mm["sep"] != sep:
            continue
        if padding and len(mm["num"]) != padding:
            continue
        numbers.append(int(mm["num"]))
    numbers = sorted(set(numbers))
    if len(numbers) < MIN_SEQUENCE:
        return None
    return Sequence(p.parent, prefix, sep, ext, padding, numbers)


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
