"""작업 스레드가 읽는 중에 창을 닫거나 앱을 끝내도 멈추지 않는다(별도 프로세스 + 시간 제한)."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


@pytest.mark.parametrize("mode", ["stuck", "release"])
@pytest.mark.parametrize("case", ["sidebar", "browser", "texture", "thumbs", "board"])
def test_close_while_reading(tmp_path, case, mode):
    env = dict(os.environ, CMV_TEST_HIDE="1", ONEVIEW_NOAUDIO="1", PYTHONPATH=str(HERE.parent / "src"),
               ONEVIEW_SETTINGS_DIR=str(tmp_path / "cfg"), ONEVIEW_THUMB_DIR=str(tmp_path / "thumbs"),
               ONEVIEW_CACHE_DIR=str(tmp_path / "cache"))
    env.pop("QT_QPA_PLATFORM", None)          # 다른 시험이 남긴 offscreen 대신 숨김 모드의 실제 창
    r = subprocess.run([sys.executable, str(HERE / "close_scan_probe.py"), case, str(tmp_path), mode],
                       env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40)
    assert r.returncode == 0 and "END" in r.stdout, r.stderr[-3000:]
    assert "Traceback" not in r.stderr, r.stderr[-3000:]
