"""Model 을 바이트로 옮기는 형식: 길이(4바이트) + JSON 머리 + 배열 바이트. 읽기 프로세스의 파이프와 Blender 변환 결과 파일이 같이 쓴다.
Blender 안의 파이썬에서도 불러오므로 numpy 말고는 의존하지 않는다."""
import json
import struct

import numpy as np


def write(fp, kind: str, meta: dict, arr: dict) -> None:
    arrs = [(k, np.ascontiguousarray(a)) for k, a in arr.items()]
    head = json.dumps({"kind": kind, "meta": meta, "arr": [[k, a.dtype.str, list(a.shape)] for k, a in arrs]}, ensure_ascii=False).encode("utf-8", "replace")
    fp.write(struct.pack("<I", len(head)))
    fp.write(head)
    for _k, a in arrs:
        if a.size:
            fp.write(memoryview(a).cast("B"))
    fp.flush()


def _fill(fp, n: int) -> np.ndarray:
    buf = np.empty(n, np.uint8)
    mv, o = memoryview(buf), 0
    while o < n:
        k = fp.readinto(mv[o:])
        if not k:
            raise EOFError
        o += k
    return buf


def read(fp):
    """(kind, meta, 배열들) 또는 끝이면 None. 도중에 끊기면 EOFError"""
    h = fp.read(4)
    if len(h) < 4:
        return None
    head = json.loads(_fill(fp, struct.unpack("<I", h)[0]).tobytes())
    out = {}
    for k, dt, shape in head["arr"]:
        n = int(np.prod(shape, dtype=np.int64)) * np.dtype(dt).itemsize
        out[k] = (_fill(fp, n) if n else np.empty(0, np.uint8)).view(dt).reshape(shape)
    return head["kind"], head["meta"], out
