"""blender_dump.py 를 그대로 돌리되 함수마다 걸린 시간을 잰다. 환경 CMV_PROF = 결과 json, CMV_T0 = 시작 시각"""
import json
import os
import sys
import time

t0 = time.time()
import bpy  # noqa: E402

T = {"start": t0 - float(os.environ["CMV_T0"])}
dump = os.environ["CMV_DUMP"]
a = time.time()
sys.path.insert(0, os.path.dirname(dump))
import numpy  # noqa: E402,F401
import scene as S  # noqa: E402
import wire  # noqa: E402
T["import"] = time.time() - a
g = {"__file__": dump, "__name__": "d"}
exec(compile(open(dump, encoding="utf-8").read().rsplit("main()", 1)[0], dump, "exec"), g)


def wrap(o, name, key):
    f = getattr(o, name)

    def w(*x, **k):
        a = time.time()
        try:
            return f(*x, **k)
        finally:
            T[key] = T.get(key, 0) + time.time() - a
            T["n_" + key] = T.get("n_" + key, 0) + 1
    setattr(o, name, w)


D = g["Dump"]
for o, n, k in ((D, "mesh", "mesh"), (D, "material", "material"), (S.Builder, "add", "add"), (S.Builder, "finish", "finish"), (S.TextureFinder, "find", "find"),
                (wire, "write", "write")):
    wrap(o, n, k)
src, dst = sys.argv[sys.argv.index("--") + 1:]
a = time.time()
bpy.ops.wm.open_mainfile(filepath=src, load_ui=False, use_scripts=False)
T["open"] = time.time() - a
a = time.time()
bpy.context.evaluated_depsgraph_get()
T["eval"] = time.time() - a
a = time.time()
T["inst"] = sum(1 for _ in bpy.context.evaluated_depsgraph_get().object_instances)
T["iterate"] = time.time() - a
a = time.time()
m = D().run()
T["run"] = time.time() - a
with open(dst, "wb") as f:
    wire.write(f, "model", m.meta, m.arr)
T["bytes"] = os.path.getsize(dst)
T |= {k: m.meta[k] for k in ("tris", "verts", "objects")}
T["end"] = time.time()
json.dump(T, open(os.environ["CMV_PROF"], "w"))
