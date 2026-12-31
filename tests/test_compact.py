"""「간략히 보기」: 실제 창(숨김)·OpenGL·mpv 로 별도 프로세스(compact_probe.py)에서 확인한다.
GL·ffmpeg 가 없는 환경에서는 건너뛴다."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg 없음")
    d = tmp_path_factory.mktemp("compact")
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    env |= {"CMV_TEST_HIDE": "1", "ONEVIEW_NOAUDIO": "1", "ONEVIEW_SETTINGS_DIR": str(d / "s"),
            "ONEVIEW_THUMB_DIR": str(d / "t"), "ONEVIEW_CACHE_DIR": str(d / "c")}
    r = subprocess.run([sys.executable, str(Path(__file__).with_name("compact_probe.py")), str(d)],
                       capture_output=True, text=True, timeout=280, env=env)
    lines = [x for x in r.stdout.splitlines() if x.startswith("{")]
    if not lines:
        if "GL 초기화 실패" in r.stderr:
            pytest.skip("GL 을 쓸 수 없음")
        raise AssertionError(f"종료 {r.returncode}\n{r.stderr[-3000:]}")
    return json.loads(lines[-1])


def _all(checks: dict):
    bad = {k: v for k, v in checks.items() if not v[0]}
    assert not bad, bad


@pytest.mark.parametrize("group", ["enter", "bar", "leave", "esc", "files", "compare", "unavailable", "narrow", "close", "resize", "keys", "lift"])
def test_compact(probe, group):
    assert probe[group], group
    _all(probe[group])
