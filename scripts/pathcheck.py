"""한글·일본어·공백·괄호 경로 점검: 창·GL 없이 mpv(vo=null)만으로 파일·시퀀스가 열리는지 확인한다.
사용: uv run python scripts/pathcheck.py   (실패하면 종료 코드 1, 윈도우 CI 에서도 실행 가능)"""
import os
import shutil
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

os.environ["ONEVIEW_NOAUDIO"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from PIL import Image  # noqa: E402

from oneview.media import detect_sequence  # noqa: E402
from oneview.player import Player  # noqa: E402

root = Path(tempfile.mkdtemp(prefix="oneview-path-"))
d = root / "한글 폴더" / "테스트 (1)"
d.mkdir(parents=True)
Image.new("RGB", (320, 180), (200, 40, 40)).save(d / "결전 컷 (1).png")
Image.new("RGB", (640, 360), (40, 200, 40)).save(d / "日本語 テスト.jpg")
Image.new("RGB", (100, 50), (40, 40, 200)).save(d / unicodedata.normalize("NFD", "자모분리.png"))
for i in range(1, 6):
    Image.new("RGB", (200, 100), (i * 40, 20, 20)).save(d / f"결전_{i:04d}.png")
results = []


def wait(cond, t=10.0):
    end = time.time() + t
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def check(name, src, size, frames=None):
    p = Player(headless=True)
    try:
        p.load(src, 24.0)
        ok = wait(lambda: p.size == size)
        if ok and frames:
            ok = wait(lambda: p.frame_count == frames)
        detail = f"size={p.size} frames={p.frame_count}"
    finally:
        p.m.terminate()
    results.append(ok)
    print("PASS" if ok else "FAIL", name, detail, flush=True)


check("한글·공백·괄호 PNG", d / "결전 컷 (1).png", (320, 180))
check("일본어 JPG", d / "日本語 テスト.jpg", (640, 360))
check("자모 분리(NFD) 이름 PNG", d / unicodedata.normalize("NFD", "자모분리.png"), (100, 50))
seq = detect_sequence(d / "결전_0003.png")
results.append(seq is not None and seq.count == 5)
print("PASS" if results[-1] else "FAIL", "한글 시퀀스 인식", seq and seq.count)
if seq:
    check("한글 시퀀스(mf 목록 UTF-8)", seq, (200, 100), 5)
shutil.rmtree(root, ignore_errors=True)
print(f"{sum(results)}/{len(results)} 통과")
sys.exit(0 if all(results) else 1)
