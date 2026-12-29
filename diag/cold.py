"""차가운 첫 실행: 그냥 / 옆에서 미리 읽기(같이 시작) / 다 읽고 실행. purge 를 매번 한다."""
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

exe = Path(sys.argv[1])
here = Path(__file__).parent
files = [exe, *exe.parent.glob("*.dll"), *exe.parent.glob("blender.shared/*.dll"), *exe.parent.glob("blender.crt/*.dll")]
vd = next(p for p in exe.parent.iterdir() if p.is_dir() and p.name[0].isdigit())
np_ = list((vd / "python").rglob("*.pyd")) + list((vd / "python").rglob("*.dll"))


def read(fs, n=4):
    q = sorted(fs, key=lambda f: -f.stat().st_size)

    def job():
        buf = bytearray(1 << 20)
        while q:
            try:
                f = q.pop(0)
            except IndexError:
                return
            with open(f, "rb", 0) as h:
                while h.readinto(buf):
                    pass
    ts = [threading.Thread(target=job) for _ in range(n)]
    for t in ts:
        t.start()
    return ts


def run():
    subprocess.run([str(exe), "-b", "--factory-startup", "-noaudio", "--python-expr", "import numpy"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


print("파일", len(files), sum(f.stat().st_size for f in files) / 1e6, "MB +", len(np_), sum(f.stat().st_size for f in np_) / 1e6)
res = {}
for r in range(6):
    for k in ("그냥", "같이 4", "같이 1", "먼저 4"):
        subprocess.run([sys.executable, str(here / "wintool.py"), "purge"], stdout=subprocess.DEVNULL)
        time.sleep(1)
        a = time.time()
        ts = read(files, int(k[-1])) if k != "그냥" else []
        if k.startswith("먼저"):
            for t in ts:
                t.join()
        rd = time.time() - a
        run()
        b = time.time() - a
        for t in ts:
            t.join()
        res.setdefault(k, []).append(b)
        print(r, k, f"{b:.1f} (읽기 {rd:.1f})", flush=True)
a = time.time(); run(); print("따뜻할 때 그냥", time.time() - a)
a = time.time(); read(files); run(); print("따뜻할 때 같이 4", time.time() - a)
for k, v in res.items():
    print("중앙", k, f"{statistics.median(v):.1f}", "최대", f"{max(v):.1f}")
