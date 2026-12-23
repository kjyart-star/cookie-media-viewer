"""시퀀스 재생 fps: 목록·단계 이동·시퀀스별 기억·여는 fps 고르기. Qt 의존 없음(점검이 직접 검증한다)."""
from __future__ import annotations

import json

DEFAULT_FPS = 24.0
MIN_FPS, MAX_FPS = 1.0, 120.0
PRESETS = (12.0, 15.0, 23.976, 24.0, 25.0, 29.97, 30.0, 48.0, 50.0, 60.0)
_MAP_KEY = "seq_fps_map"
_MAP_MAX = 400   # 기억해 두는 시퀀스 수(오래된 것부터 잊는다)


def clamp(v) -> float:
    return max(MIN_FPS, min(MAX_FPS, float(v)))


def same(a: float, b: float) -> bool:
    return abs(float(a) - float(b)) < 0.0005


def fps_text(v: float) -> str:
    return f"{v:g}"


def parse(text: str) -> float | None:
    """사용자가 친 fps 글 -> 1~120 으로 맞춘 값. 읽을 수 없으면 None. (「24」 「23.976」 「24 fps」 「29,97」)"""
    t = (text or "").strip().lower().replace("fps", "").replace(",", ".").strip()
    try:
        v = float(t)
    except ValueError:
        return None
    return clamp(v) if v == v else None   # nan 거르기


def step(cur: float, direction: int, presets=PRESETS) -> float:
    """목록에서 한 칸 위(+1)/아래(-1). 목록에 없는 값이면 그 위/아래의 가장 가까운 목록 값. 끝에서는 그대로."""
    if direction > 0:
        up = [p for p in presets if p > cur + 0.0005]
        return up[0] if up else float(cur)
    dn = [p for p in presets if p < cur - 0.0005]
    return dn[-1] if dn else float(cur)


def seq_key(seq) -> str:
    """시퀀스를 가리키는 기억 키: 폴더 + prefix + 구분자 + 확장자 + 자릿수"""
    return "|".join((str(seq.folder), seq.prefix, seq.sep, seq.ext.lower(), str(seq.padding or 0)))


class SeqFpsMemory:
    """시퀀스별 fps 기억(QSettings 의 JSON 한 칸). settings 가 None 이면 메모리에만 둔다."""

    def __init__(self, settings=None):
        self.s = settings
        self._mem: dict[str, float] = {}

    def _load(self) -> dict[str, float]:
        if self.s is None:
            return dict(self._mem)
        try:
            d = json.loads(str(self.s.value(_MAP_KEY, "") or "{}"))
        except ValueError:
            return {}
        return {k: float(v) for k, v in d.items() if isinstance(v, (int, float))} if isinstance(d, dict) else {}

    def _save(self, d: dict[str, float]):
        while len(d) > _MAP_MAX:
            d.pop(next(iter(d)))
        if self.s is None:
            self._mem = d
        else:
            self.s.setValue(_MAP_KEY, json.dumps(d, ensure_ascii=False))

    def get(self, seq) -> float | None:
        v = self._load().get(seq_key(seq))
        return clamp(v) if v else None

    def put(self, seq, fps: float):
        d = self._load()
        k = seq_key(seq)
        d.pop(k, None)           # 맨 뒤(가장 최근)로
        d[k] = clamp(fps)
        self._save(d)


def initial_fps(seqs, memory: SeqFpsMemory, default: float = DEFAULT_FPS, ref_fps: float | None = None) -> float:
    """새로 여는 시퀀스들(seqs)에 줄 fps.
    비교 중(남아 있는 다른 시퀀스 칸이 있으면 그 fps = ref_fps)이면 모든 칸이 같은 fps 를 쓴다.
    아니면 첫 시퀀스의 기억값, 기억이 없으면 기본값(전역 마지막 값이 아니라 default)."""
    if ref_fps:
        return clamp(ref_fps)
    for s in seqs:
        v = memory.get(s)
        if v:
            return v
        break
    return clamp(default)
