"""한글·일본어·공백·괄호 경로 점검: 창·GL 없이 mpv(vo=null)만으로 파일·시퀀스가 열리는지 확인한다.
사용: uv run python scripts/pathcheck.py   (실패하면 종료 코드 1, 윈도우 CI 에서도 실행 가능). 본문은 src/oneview/qa.py."""
import os
import sys
from pathlib import Path

os.environ["ONEVIEW_NOAUDIO"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from oneview import qa  # noqa: E402

results = qa.path_checks()
print(f"{sum(r[1] for r in results)}/{len(results)} 통과")
sys.exit(0 if all(r[1] for r in results) else 1)
