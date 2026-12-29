"""convert() 경로의 단계별 시간: python bench.py 장면폴더 임시폴더 [이름...]"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.environ["CMV_SRC"])
from oneview.model3d import blend, textures  # noqa: E402

HERE = Path(__file__).parent
real = blend.command


def one(src: Path, tmp: Path, prof: bool):
    dst, js = tmp / "o.cmv3d", tmp / "p.json"
    for p in (dst, js):
        p.unlink(missing_ok=True)
    blend.command = real
    if prof:
        def command(*a):
            c = real(*a)
            os.environ["CMV_DUMP"] = c[c.index("--python") + 1]
            c[c.index("--python") + 1] = str(HERE / "prof.py")
            return c
        blend.command = command
        os.environ["CMV_PROF"] = str(js)
    a = time.time()
    blend.find_blender()
    f = time.time() - a
    os.environ["CMV_T0"] = str(time.time())
    a = time.time()
    try:
        m = blend.convert(src, dst, timeout=900)
    except blend.ModelError as e:
        return print(src.stem, "실패", e.code, e.detail, f"{time.time() - a:.2f}s", flush=True)
    total, ended = time.time() - a, time.time()
    a = time.time()
    blend.read_cache(dst)
    rd = time.time() - a
    t = json.loads(js.read_text()) if prof else {}
    if t:
        t["exit"] = ended - t.pop("end")
    print('   ', {k: hashlib.sha1(v.tobytes()).hexdigest()[:6] for k, v in m.arr.items()}, m.meta['tris'], [round(x, 3) for b in m.meta['bounds'] for x in b])
    h = hashlib.sha1()
    for k in sorted(m.arr):
        h.update(k.encode() + m.arr[k].tobytes())
    h.update(json.dumps(m.meta["materials"] + m.meta["parts"] + m.meta["bounds"]).encode())
    print(f"{src.stem:10} {'prof' if prof else 'real'} total {total:6.2f} find_blender {f:.3f} read {rd:.2f} sha {h.hexdigest()[:10]} "
          + " ".join(f"{k}={v:.2f}" if isinstance(v, float) else f"{k}={v}" for k, v in t.items()), flush=True)
    if m.meta.get("stages"): print("   ", m.meta["stages"], flush=True)
    return m


if __name__ == "__main__":
    d, tmp, *names = sys.argv[1:]
    Path(tmp).mkdir(parents=True, exist_ok=True)
    for p in sorted(Path(d).glob("*.blend")):
        if names and p.stem not in names:
            continue
        for prof in (True, False):
            m = one(p, Path(tmp), prof)
        if m is not None and p.stem == "textures":
            a = time.time()
            n = len(m.meta["images"])
            for i in m.meta["images"]:
                textures.decode(i, m.arr, textures.side_limit(n))
            print(f"textures decode(한 스레드) {n}장 {time.time() - a:.2f}", flush=True)
