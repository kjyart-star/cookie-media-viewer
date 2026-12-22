"""자가 점검: 실제 창을 띄워 레이아웃별 캡처·동기·시퀀스·확대·4슬롯 재생을 자동 확인한다.
사용: ONEVIEW_NOAUDIO=1 uv run python scripts/selfcheck.py <테스트 미디어 폴더> [출력 폴더]
미디어는 scripts/make_testmedia.py 로 만든다. 점검 본문은 src/oneview/qa.py (설치본의 --qa 와 공유)."""
import os
import sys
from pathlib import Path

os.environ.setdefault("ONEVIEW_NOAUDIO", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from oneview import qa  # noqa: E402
from oneview.__main__ import make_app  # noqa: E402

if os.environ.get("CMV_TEST_HIDE") not in ("screen", "0"):  # 점검은 화면에 창을 띄우지 않는다(숨김 모드)
    os.environ["CMV_TEST_HIDE"] = "1"
app = make_app()
sys.exit(qa.run_full(app, Path(sys.argv[1]), Path(sys.argv[2]) if len(sys.argv) > 2 else Path("selfcheck_out")))
