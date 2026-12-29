"""임시 진단(diag/close-crash 전용): 변형마다 N 번 돌려 종료 코드와 마지막 표식을 센다.

사용: diag_close.py <횟수> <이름=src 폴더:case:mode> ..."""
import collections
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
n = int(sys.argv[1])
summary = []
for spec in sys.argv[2:]:
    name, rest = spec.split("=", 1)
    rest, *extra = rest.split("+")
    src, case, mode = rest.rsplit(":", 2)
    tally, shown = collections.Counter(), 0
    for i in range(n):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            env = dict(os.environ, CMV_TEST_HIDE="1", ONEVIEW_NOAUDIO="1", PYTHONPATH=str(Path(src).resolve()),
                       ONEVIEW_SETTINGS_DIR=d + "/cfg", ONEVIEW_THUMB_DIR=d + "/th", ONEVIEW_CACHE_DIR=d + "/ca")
            env.update(x.split("=", 1) for x in extra)
            try:
                r = subprocess.run([sys.executable, env.get("DIAG_SCRIPT") or str(HERE / "diag_probe.py"), case, d, mode], env=env, timeout=40,
                                   capture_output=True, text=True, encoding="utf-8", errors="replace")
                code, out, err = r.returncode, r.stdout, r.stderr
            except subprocess.TimeoutExpired:
                code, out, err = "timeout", "", ""
        marks = [x[1:] for x in out.split() if x.startswith("@")]
        last = marks[-1] if marks else "-"
        if i == 0:
            print(name, [x for x in out.splitlines() if x.startswith("GL")], flush=True)
        tally[(code if code == "timeout" else hex(code & 0xFFFFFFFF), last)] += 1
        if code != 0 and shown < 2:
            shown += 1
            print(f"----- {name} #{i} code={code} last={last}\n{err[-5000:]}", flush=True)
    bad = sum(v for (c, _l), v in tally.items() if c != "0x0")
    line = f"{name}: 충돌 {bad}/{n}  {dict(tally)}"
    summary.append(line)
    print(line, flush=True)
print("===== 요약\n" + "\n".join(summary))
