"""시퀀스 fps: 목록 이동·입력 해석·시퀀스별 기억·여는 fps 고르기(순수 로직)"""
from pathlib import Path

from oneview.media import Sequence
from oneview.ui import seqfps as S


def _seq(prefix="shot", folder="/a/b", padding=4, ext=".EXR"):
    return Sequence(Path(folder), prefix, "_", ext, padding, [1, 2, 3], {})


def test_parse_clamps_and_rejects():
    assert S.parse("24") == 24.0 and S.parse(" 23.976 fps ") == 23.976 and S.parse("29,97") == 29.97
    assert S.parse("0") == 1.0 and S.parse("500") == 120.0 and S.parse("-3") == 1.0
    assert S.parse("") is None and S.parse("abc") is None and S.parse("nan") is None


def test_step_through_presets():
    assert S.step(24, 1) == 25 and S.step(24, -1) == 23.976
    assert S.step(23.976, -1) == 15 and S.step(60, 1) == 60 and S.step(12, -1) == 12
    assert S.step(26, 1) == 29.97 and S.step(26, -1) == 25         # 목록에 없으면 위/아래 가장 가까운 값
    assert S.step(1, 1) == 12 and S.step(120, -1) == 60


def test_memory_per_sequence_roundtrip_and_cap():
    m = S.SeqFpsMemory()
    a, b = _seq("a"), _seq("b")
    assert m.get(a) is None
    m.put(a, 12)
    m.put(b, 30)
    assert m.get(a) == 12 and m.get(b) == 30
    assert m.get(_seq("a", ext=".exr")) == 12          # 확장자 대소문자는 같은 시퀀스
    assert m.get(_seq("a", folder="/other")) is None   # 폴더가 다르면 다른 시퀀스
    m.put(a, 500)
    assert m.get(a) == 120
    for i in range(S._MAP_MAX + 5):
        m.put(_seq(f"s{i}"), 25)
    assert m.get(a) is None and m.get(_seq(f"s{S._MAP_MAX + 4}")) == 25   # 오래된 것부터 잊는다


def test_initial_fps_rules():
    m = S.SeqFpsMemory()
    a, b = _seq("a"), _seq("b")
    m.put(a, 12)
    assert S.initial_fps([a], m) == 12                       # 기억
    assert S.initial_fps([b], m) == 24                       # 기억 없음 -> 기본 24(마지막으로 쓴 값이 아님)
    assert S.initial_fps([b], m, default=25) == 25
    assert S.initial_fps([a, b], m) == 12                    # 같이 여는 시퀀스들은 첫 시퀀스 값으로 통일
    assert S.initial_fps([a], m, ref_fps=30) == 30           # 이미 열린 시퀀스 칸이 있으면 같은 fps
    assert S.initial_fps([], m) == 24
