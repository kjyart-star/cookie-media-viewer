"""deadpath.blend 를 파일·폴더가 많은 곳(내려받기 폴더 흉내)에 둔다: 옆에 폴더 80개(각 2000개), 위 폴더에 파일 20000개"""
import shutil
import sys
from pathlib import Path

src, top = Path(sys.argv[1]), Path(sys.argv[2])
d = top / "down"
for i in range(80):
    (d / f"f{i:03}").mkdir(parents=True)
    for k in range(2000):
        (d / f"f{i:03}" / f"x{k}.dat").touch()
for k in range(20000):
    (top / f"y{k}.dat").touch()
    if k < 5000:
        (d / f"z{k}.dat").touch()
shutil.copy(src, d / "crowd.blend")
