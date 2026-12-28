"""STL · PLY · 3MF · VOX · DAE 읽기(표준 라이브러리 + numpy)."""
from __future__ import annotations

import re
import struct
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np

from .scene import (POINT, Z_UP, Builder, ModelError, TextureFinder, face_edges, smooth_normals, srgb_colors, triangulate,
                    trs_matrix)

ZIP_LIMIT = 2 * 1024 ** 3      # 압축을 푼 크기 한도(압축 폭탄)


def load(path: Path):
    b = {"stl": _stl, "ply": _ply, "3mf": _3mf, "vox": _vox, "dae": _dae}[path.suffix.lower().lstrip(".")](path)
    if not b._chunks:
        raise ModelError("empty")
    if b.meta["tex_missing"]:
        b.note("tex_missing", b.meta["tex_missing"])
    return b.finish(), None


# ---------------- STL ----------------
def _stl(path: Path) -> Builder:
    data = path.read_bytes()
    b = Builder("STL")
    n = struct.unpack("<I", data[80:84])[0] if len(data) >= 84 else 0
    if n and 84 + 50 * n <= len(data):                     # 「solid」로 시작하는 바이너리도 있어 크기로 먼저 가른다
        tri = np.frombuffer(data, np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]), n, 84)["v"].reshape(-1, 3)
    elif data[:5].lower() == b"solid":
        body = data[data.find(b"\n") + 1:]
        for w in (b"facet normal", b"outer loop", b"vertex", b"endloop", b"endfacet"):
            body = body.replace(w, b"").replace(w.upper(), b"")
        i = body.lower().find(b"endsolid")
        num = np.fromstring(body[:i if i >= 0 else None].decode("ascii", "ignore"), np.float32, sep=" ")
        tri = num[:len(num) // 12 * 12].reshape(-1, 4, 3)[:, 1:].reshape(-1, 3)
    else:
        raise ModelError("bad", "STL 이 아님")
    if len(tri):
        b.add(tri, world=Z_UP)
        b.meta["objects"] = 1
    b.note("no_color")
    return b


# ---------------- PLY ----------------
_PLY = {"char": "i1", "int8": "i1", "uchar": "u1", "uint8": "u1", "short": "i2", "int16": "i2", "ushort": "u2", "uint16": "u2",
        "int": "i4", "int32": "i4", "uint": "u4", "uint32": "u4", "float": "f4", "float32": "f4", "double": "f8", "float64": "f8"}


def _ply(path: Path) -> Builder:
    data = path.read_bytes()
    end = data.find(b"end_header")
    if not data.startswith(b"ply") or end < 0:
        raise ModelError("bad", "PLY 머리 없음")
    o = data.index(b"\n", end) + 1
    fmt, elems = "", []
    for line in data[:end].decode("ascii", "replace").splitlines():
        w = line.split()
        if w[:1] == ["format"]:
            fmt = w[1]
        elif w[:1] == ["element"]:
            elems.append((w[1], int(w[2]), []))
        elif w[:1] == ["property"]:
            elems[-1][2].append((w[-1], tuple(_PLY[x] for x in w[2:4]) if w[1] == "list" else _PLY[w[1]]))
    out = {}
    if fmt == "ascii":
        num = np.fromstring(data[o:].decode("ascii", "ignore"), np.float64, sep=" ")
        at = 0
        for name, n, props in elems:
            if not any(isinstance(t, tuple) for _p, t in props):
                a = num[at:at + n * len(props)].reshape(n, len(props))
                out[name] = {p: a[:, k] for k, (p, _t) in enumerate(props)}
                at += n * len(props)
            else:
                out[name], at = _ply_lists(num, at, n, props)
    else:
        e = {"binary_little_endian": "<", "binary_big_endian": ">"}.get(fmt)
        if e is None:
            raise ModelError("bad", f"PLY 형식 {fmt}")
        for name, n, props in elems:
            if not any(isinstance(t, tuple) for _p, t in props):
                dt = np.dtype([(p, e + t) for p, t in props])
                a = np.frombuffer(data, dt, n, o)
                out[name] = {p: a[p] for p, _t in props}
                o += dt.itemsize * n
            else:
                out[name], o = _ply_binary_lists(data, o, n, props, e)
    v, b = out["vertex"], Builder("PLY")
    pos = np.stack([v["x"], v["y"], v["z"]], 1).astype(np.float32)
    nrm = np.stack([v["nx"], v["ny"], v["nz"]], 1).astype(np.float32) if "nx" in v else None
    col = None
    names = next((k for k in (("red", "green", "blue"), ("diffuse_red", "diffuse_green", "diffuse_blue"), ("r", "g", "b")) if k[0] in v), None)
    if names:
        c = np.stack([v[k] for k in names], 1)
        c = c * 255 if c.dtype.kind == "f" and len(c) and c.max() <= 1.0 else c
        col = srgb_colors(np.clip(c, 0, 255).astype(np.uint8), np.clip(v["alpha"], 0, 255).astype(np.uint8) if "alpha" in v and v["alpha"].dtype.kind != "f" else None)
        col[:, 3] = 65535
    elif "f_dc_0" in v:                                  # 가우시안 스플랫: 점과 기본색만
        c = 0.5 + 0.28209479 * np.stack([v["f_dc_0"], v["f_dc_1"], v["f_dc_2"]], 1)
        col, nrm = srgb_colors((np.clip(c, 0, 1) * 255).astype(np.uint8)), None
        b.note("splat")
    uk = next((k for k in (("s", "t"), ("u", "v"), ("texture_u", "texture_v")) if k[0] in v), None)
    uv = np.stack([v[uk[0]], 1 - v[uk[1]]], 1).astype(np.float32) if uk else None
    b.meta["objects"] = 1
    face = out.get("face", {}).get("list")
    if face is None or not len(face[0]):
        b.add(pos, nrm=nrm, col=col, kind=POINT, world=Z_UP)
        return b
    count, idx = face
    if len(idx) and (idx.min() < 0 or idx.max() >= len(pos)):
        raise ModelError("bad", "면 번호가 범위를 벗어남")
    begin = np.concatenate([[0], np.cumsum(count)[:-1]])
    tri, _own = triangulate(begin, count, pos[idx])
    t = idx[tri]
    edge = idx[face_edges(begin, count, len(idx))] if count.max() > 3 else None
    b.add(pos, t, nrm=nrm if nrm is not None else smooth_normals(pos, t), col=col, uv0=uv, edge=edge, world=Z_UP)
    if col is None:
        b.note("no_color")
    return b


def _ply_lists(num: np.ndarray, at: int, n: int, props) -> tuple[dict, int]:
    want = next((k for k, (p, t) in enumerate(props) if isinstance(t, tuple) and p in ("vertex_indices", "vertex_index")), -1)
    if len(props) == 1 and n:                            # 흔한 경우: 모든 면의 모서리 수가 같다
        c = int(num[at])
        a = num[at:at + n * (c + 1)]
        if len(a) == n * (c + 1) and (a[::c + 1] == c).all():
            return {"list": (np.full(n, c), a.reshape(n, c + 1)[:, 1:].astype(np.int64).ravel())}, at + n * (c + 1)
    count, idx = [], []
    for _ in range(n):
        for k, (_p, t) in enumerate(props):
            if isinstance(t, tuple):
                c = int(num[at])
                if k == want:
                    count.append(c)
                    idx.append(num[at + 1:at + 1 + c])
                at += 1 + c
            else:
                at += 1
    return {"list": (np.array(count, np.int64), np.concatenate(idx).astype(np.int64) if idx else np.zeros(0, np.int64))}, at


def _ply_binary_lists(data: bytes, o: int, n: int, props, e: str) -> tuple[dict, int]:
    want = next((p for p, t in props if isinstance(t, tuple) and p in ("vertex_indices", "vertex_index")), None)
    if n:                                                # 흔한 경우: 첫 면과 같은 모양이 끝까지 이어진다
        dt, at = [], o
        for p, t in props:
            if isinstance(t, tuple):
                c = int(np.frombuffer(data, e + t[0], 1, at)[0])
                dt += [(p + "#", e + t[0]), (p, e + t[1], (c,))]
                at += np.dtype(t[0]).itemsize + c * np.dtype(t[1]).itemsize
            else:
                dt.append((p, e + t))
                at += np.dtype(t).itemsize
        dt = np.dtype(dt)
        if o + dt.itemsize * n <= len(data):
            a = np.frombuffer(data, dt, n, o)
            if all((a[k] == a[k][0]).all() for k in dt.names if k.endswith("#")):
                lst = a[want].astype(np.int64) if want else np.zeros((0, 3), np.int64)
                return {"list": (np.full(len(lst), lst.shape[1]), lst.ravel())}, o + dt.itemsize * n
    code = {"i1": "b", "u1": "B", "i2": "h", "u2": "H", "i4": "i", "u4": "I", "f4": "f", "f8": "d"}
    count, idx = [], []
    for _ in range(n):
        for p, t in props:
            if isinstance(t, tuple):
                c = struct.unpack_from(e + code[t[0]], data, o)[0]
                o += np.dtype(t[0]).itemsize
                if p == want:
                    count.append(c)
                    idx.extend(struct.unpack_from(f"{e}{c}{code[t[1]]}", data, o))
                o += c * np.dtype(t[1]).itemsize
            else:
                o += np.dtype(t).itemsize
    return {"list": (np.array(count, np.int64), np.array(idx, np.int64))}, o


# ---------------- 3MF ----------------
_V3 = re.compile(rb"<(?:\w+:)?vertex\s([^>]*?)/?>")
_T3 = re.compile(rb"<(?:\w+:)?triangle\s([^>]*?)/?>")


def _attr(block: list[bytes], name: bytes, kind, default=None) -> np.ndarray:
    """태그 속성 묶음에서 한 속성만 숫자로. 없으면 default 로 채운다"""
    rx = re.compile(rb'(?<![\w:])' + name + rb'\s*=\s*"([^"]*)"')
    got = [rx.search(x) for x in block]
    if default is None and any(g is None for g in got):
        raise ModelError("bad", f"3MF 속성 {name.decode()}")
    return np.array([default if g is None else g[1] for g in got], object if kind is bytes else None).astype(kind) if got else np.zeros(0, kind)


def _3mf(path: Path) -> Builder:
    ns = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
    mat_ns = "{http://schemas.microsoft.com/3dmanufacturing/material/2015/02}"
    prod = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}path"
    with zipfile.ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > ZIP_LIMIT:
            raise ModelError("too_big", "압축을 푼 크기")
        names = {n.lower(): n for n in z.namelist()}
        root = "3d/3dmodel.model"
        if "_rels/.rels" in names:
            for r in ET.fromstring(z.read(names["_rels/.rels"])):
                if r.get("Type", "").endswith("/3dmodel"):
                    root = r.get("Target", "").lstrip("/").lower()
        docs: dict[str, tuple] = {}

        def doc(name: str):
            """모델 한 장: (단위, 물체 표, 색 묶음 표, build 항목). 정점·삼각형은 XML 트리로 만들지 않고 따로 뽑는다(백만 개면 몇 초가 걸린다)"""
            name = name.lstrip("/").lower()
            if name in docs:
                return docs[name]
            if name not in names:
                raise ModelError("missing", name)
            raw, blocks = z.read(names[name]), []

            def cut(m):
                blocks.append(m[0])
                return b"<block/>"

            slim = re.sub(rb"<(?:\w+:)?vertices\b.*?</(?:\w+:)?vertices\s*>|<(?:\w+:)?triangles\b.*?</(?:\w+:)?triangles\s*>", cut, raw, flags=re.S)
            x = ET.fromstring(slim)
            it, objs, colors = iter(blocks), {}, {}
            for o in x.iter(ns + "object"):
                mesh = o.find(ns + "mesh")
                geo = None
                if mesh is not None:
                    geo = [next(it) for c in mesh if c.tag.endswith("block")]
                objs[o.get("id")] = (o, geo)
            for g in list(x.iter(ns + "basematerials")) + list(x.iter(mat_ns + "colorgroup")):
                cs = [(c.get("displaycolor") or c.get("color") or "#CCCCCC").lstrip("#") for c in g]
                colors[g.get("id")] = np.array([[int(c[k:k + 2], 16) for k in (0, 2, 4)] for c in cs], np.uint8).reshape(-1, 3)
            docs[name] = (x.get("unit", "millimeter"), objs, colors, [i for i in x.iter(ns + "item")])
            return docs[name]

        unit, _objs, _colors, items = doc(root)
        b = Builder("3MF", {"millimeter": "mm", "centimeter": "cm", "meter": "m", "inch": "in", "foot": "ft", "micron": "um"}.get(unit, unit))

        def tf(e) -> np.ndarray:
            m = np.eye(4)
            if e.get("transform"):
                m[:3] = np.array(e.get("transform").split(), np.float64).reshape(4, 3).T
            return m

        def put(where: str, oid: str, world: np.ndarray, depth: int):
            _u, objs, colors, _i = doc(where)
            if depth > 16 or oid not in objs:
                return
            o, geo = objs[oid]
            if geo:
                vs, ts = _V3.findall(geo[0]), _T3.findall(geo[1]) if len(geo) > 1 else []
                pos = np.stack([_attr(vs, k, np.float32) for k in (b"x", b"y", b"z")], 1)
                tri = np.stack([_attr(ts, k, np.int64) for k in (b"v1", b"v2", b"v3")], 1)
                col = None
                pid, pi = o.get("pid"), int(o.get("pindex") or 0)
                if colors and (pid in colors or b"pid=" in geo[1] or b"p1=" in geo[1]):
                    pids = _attr(ts, b"pid", bytes, (pid or "").encode())
                    c = np.full((len(tri), 3, 3), 204, np.uint8)
                    p = np.stack([_attr(ts, k, np.int64, -1) for k in (b"p1", b"p2", b"p3")], 1)
                    p[:, 0] = np.where(p[:, 0] < 0, pi, p[:, 0])
                    p = np.where(p < 0, p[:, :1], p)
                    for g in set(pids.tolist()):
                        tab = colors.get(g.decode())
                        if tab is not None and len(tab):
                            s = pids == g
                            c[s] = tab[np.minimum(p[s], len(tab) - 1)]
                    pos, col, tri = pos[tri].reshape(-1, 3), srgb_colors(c.reshape(-1, 3)), np.arange(len(tri) * 3).reshape(-1, 3)
                if len(tri):
                    b.meta["objects"] += 1
                    b.add(pos, tri, col=col, mat=plain, world=Z_UP @ world)
                    seen.append(col is not None)
            for c in o.iter(ns + "component"):
                put(c.get(prod) or where, c.get("objectid"), world @ tf(c), depth + 1)

        plain, seen = b.material("", rough=0.5), []
        for i in items:
            put(i.get(prod) or root, i.get("objectid"), tf(i), 0)
        if not any(seen):
            b.note("no_color")
    return b


# ---------------- VOX(MagicaVoxel) ----------------
def _vox(path: Path) -> Builder:
    data = path.read_bytes()
    if data[:4] != b"VOX ":
        raise ModelError("bad", "VOX 가 아님")
    models, pal, size, nodes = [], None, None, {}
    o = 8

    def text(p):
        n = struct.unpack_from("<i", data, p)[0]
        return data[p + 4:p + 4 + n].decode("ascii", "replace"), p + 4 + n

    def table(p):
        n, d = struct.unpack_from("<i", data, p)[0], {}
        p += 4
        for _ in range(max(0, min(n, 1000))):
            k, p = text(p)
            d[k], p = text(p)
        return d, p

    while o + 12 <= len(data):
        cid, n, _kids = data[o:o + 4], *struct.unpack_from("<ii", data, o + 4)
        o += 12
        if n < 0 or o + n > len(data):
            raise ModelError("bad", "VOX 조각 길이")
        if cid == b"SIZE":
            size = struct.unpack_from("<iii", data, o)
        elif cid == b"XYZI":
            k = struct.unpack_from("<i", data, o)[0]
            models.append((size, np.frombuffer(data, np.uint8, 4 * k, o + 4).reshape(-1, 4)))
        elif cid == b"RGBA":
            pal = np.frombuffer(data, np.uint8, 1024, o).reshape(256, 4)
        elif cid in (b"nTRN", b"nGRP", b"nSHP"):
            i = struct.unpack_from("<i", data, o)[0]
            _a, p = table(o + 4)
            if cid == b"nTRN":
                child = struct.unpack_from("<i", data, p)[0]
                frame = table(p + 16)[0]
                nodes[i] = ("T", [child], frame)
            else:
                k = struct.unpack_from("<i", data, p)[0]
                step = 1 if cid == b"nGRP" else 0
                ids = []
                p += 4
                for _ in range(max(0, min(k, 100000))):
                    ids.append(struct.unpack_from("<i", data, p)[0])
                    p = p + 4 if step else table(p + 4)[1]
                nodes[i] = ("G" if step else "S", ids, None)
        o += n
    b = Builder("VOX", "voxel")
    if pal is None:                                         # 색표가 없는 옛 파일: 회색 계단
        pal = np.stack([np.arange(256)] * 3 + [np.full(256, 255)], 1).astype(np.uint8)
    mat = b.material("", rough=0.7)
    faces = [None] * len(models)

    def put(k: int, m: np.ndarray):
        if not 0 <= k < len(models) or not len(models[k][1]):
            return
        if faces[k] is None:
            faces[k] = _voxel_faces(*models[k])
        pos, tri, ci, edge = faces[k]
        b.meta["objects"] += 1
        b.add(pos, tri, col=srgb_colors(pal[(ci.astype(np.int64) - 1) % 256][:, :3]), mat=mat, edge=edge, world=Z_UP @ m)

    def walk(i: int, m: np.ndarray, depth: int):
        if i not in nodes or depth > 64:
            return
        kind, ids, fr = nodes[i]
        if kind == "S":
            for k in ids:
                if 0 <= k < len(models):
                    c = np.eye(4)
                    c[:3, 3] = -np.floor(np.array(models[k][0]) / 2)
                    put(k, m @ c)
            return
        if kind == "T":
            t = np.eye(4)
            if "_t" in fr:
                t[:3, 3] = [float(x) for x in fr["_t"].split()]
            if "_r" in fr:
                r = int(fr["_r"])
                a, c = r & 3, (r >> 2) & 3
                rot = np.zeros((3, 3))
                rot[0, a], rot[1, c], rot[2, 3 - a - c] = (-1 if r & 16 else 1), (-1 if r & 32 else 1), (-1 if r & 64 else 1)
                t[:3, :3] = rot
            m = m @ t
        for c in ids:
            walk(c, m, depth + 1)

    if nodes:
        walk(0, np.eye(4), 0)
    else:
        for k in range(len(models)):
            put(k, np.eye(4))
    b.meta["verts"] = sum(len(v) for _s, v in models)
    return b


def _voxel_faces(size, vox: np.ndarray):
    """이웃이 빈 쪽 면만 만든다"""
    if min(size) <= 0 or max(size) > 4096 or size[0] * size[1] * size[2] > 1 << 30:
        raise ModelError("bad", "VOX 크기")
    g = np.zeros([s + 2 for s in size], np.uint8)
    p = vox[:, :3].astype(np.int64)
    p, c = p[(p < size).all(1)], vox[(vox[:, :3] < np.array(size)).all(1), 3]
    g[p[:, 0] + 1, p[:, 1] + 1, p[:, 2] + 1] = c
    pos, ci = [], []
    for ax in range(3):
        for s in (0, 1):
            q = p + 1
            q[:, ax] += 1 if s else -1
            see = g[q[:, 0], q[:, 1], q[:, 2]] == 0
            f = p[see]
            u, v = (ax + 1) % 3, (ax + 2) % 3
            quad = np.repeat(f[:, None], 4, 1)
            quad[:, :, ax] += s
            for k, (du, dv) in enumerate(((0, 0), (1, 0), (1, 1), (0, 1)) if s else ((0, 0), (0, 1), (1, 1), (1, 0))):
                quad[:, k, u] += du
                quad[:, k, v] += dv
            pos.append(quad.reshape(-1, 3))
            ci.append(np.repeat(c[see], 4))
    pos = np.concatenate(pos).astype(np.float32)
    n = len(pos) // 4
    begin = np.arange(n) * 4
    tri = (begin[:, None] + np.array([0, 1, 2, 0, 2, 3])).ravel()
    return pos, tri, np.concatenate(ci), face_edges(begin, np.full(n, 4), n * 4)


# ---------------- DAE(COLLADA) ----------------
def _dae(path: Path) -> Builder:
    root = ET.fromstring(path.read_bytes())
    if not root.tag.endswith("COLLADA"):
        raise ModelError("bad", "COLLADA 가 아님")
    q = root.tag[:-7]                                       # 이름공간
    ids = {e.get("id"): e for e in root.iter() if e.get("id")}

    def ref(url):
        return ids.get((url or "").lstrip("#"))

    def nums(e, kind=np.float64):
        return np.array((e.text or "").split(), kind) if e is not None else np.zeros(0, kind)

    asset = root.find(q + "asset")
    unit = asset.find(q + "unit") if asset is not None else None
    up = (asset.findtext(q + "up_axis") or "Y_UP").strip() if asset is not None else "Y_UP"
    size = float(unit.get("meter", 1)) if unit is not None else 1.0
    b = Builder("DAE", {1.0: "m", 0.01: "cm", 0.001: "mm", 0.0254: "in", 0.3048: "ft"}.get(size, f"{size:g} m"))
    finder, images, mats = TextureFinder(path), {}, {}

    def image(iid) -> int | None:
        e = ids.get(iid)
        if e is None:
            return None
        if iid not in images:
            name = (e.findtext(q + "init_from") or e.findtext(f"{q}init_from/{q}ref") or "").strip()
            name = re.sub(r"^file:/*", "/", name)
            images[iid] = b.file_image(finder.find(name, name.lstrip("/")), name.rsplit("/", 1)[-1])
        return images[iid]

    def material(mid) -> int:
        if mid not in mats:
            m = ids.get(mid)
            ie = m.find(q + "instance_effect") if m is not None else None
            fx = ref(ie.get("url")) if ie is not None else None
            prof = fx.find(q + "profile_COMMON") if fx is not None else None
            if prof is None:
                mats[mid] = -1
                return -1
            params = {p.get("sid"): p for p in prof.iter(q + "newparam")}
            shade = next((e for t in ("phong", "blinn", "lambert", "constant") for e in prof.iter(q + t)), None)

            def slot(name):
                e = shade.find(q + name) if shade is not None else None
                if e is None:
                    return None, None
                c, t = e.find(q + "color"), e.find(q + "texture")
                iid = None
                if t is not None:
                    p = params.get(t.get("texture"))
                    s = p.findtext(f"{q}sampler2D/{q}source") if p is not None else None
                    p = params.get((s or "").strip())
                    iid = (p.findtext(f"{q}surface/{q}init_from") or "").strip() if p is not None else t.get("texture")
                k = image(iid) if iid else None
                return (nums(c).tolist() if c is not None else None), (b.tex_ref(k) if k is not None else None)

            (dc, dt), (ec, et), (tc, _tt) = slot("diffuse"), slot("emission"), slot("transparent")
            tr = shade.find(q + "transparency") if shade is not None else None
            a = nums(tr.find(q + "float")) if tr is not None else np.ones(1)
            te = shade.find(q + "transparent") if shade is not None else None
            alpha = float(a[0]) if len(a) else 1.0
            if te is not None and te.get("opaque") == "RGB_ZERO" and tc:
                alpha = 1 - alpha * tc[0]
            alpha = alpha if 0.004 < alpha < 1 else 1.0
            mats[mid] = b.material(m.get("name", ""), ((dc or [1.0, 1.0, 1.0])[:3] if not dt else [1.0, 1.0, 1.0]) + [alpha], 0.0, 0.6,
                                   (1, 1, 1) if et else (ec or [0, 0, 0])[:3], "blend" if alpha < 1 else "opaque", tex={"base": dt, "emis": et})
        return mats[mid]

    cache: dict[str, list] = {}

    def source(e, comp):
        a = nums(e.find(q + "float_array"), np.float32)
        acc = e.find(f"{q}technique_common/{q}accessor")
        stride = int(acc.get("stride", comp)) if acc is not None else comp
        return a[:len(a) // stride * stride].reshape(-1, stride)

    def geometry(e) -> list:
        """[(재질 기호, 위치, 법선, uv, 색, 삼각형, 테두리)]"""
        out = []
        mesh = e.find(q + "mesh")
        for pr in mesh if mesh is not None else ():
            tag = pr.tag[len(q):]
            if tag not in ("triangles", "polylist", "polygons"):
                continue
            inp = {}
            step = 0
            for i in pr.findall(q + "input"):
                off, sem = int(i.get("offset", 0)), i.get("semantic")
                step = max(step, off + 1)
                if sem == "VERTEX":
                    for j in ref(i.get("source")).findall(q + "input"):
                        inp.setdefault(j.get("semantic"), (off, ref(j.get("source"))))
                else:
                    inp.setdefault(sem, (off, ref(i.get("source"))))
            if tag == "polygons":
                lists = [nums(p, np.int64) for p in pr.findall(q + "p")]
                count = np.array([len(x) // step for x in lists], np.int64)
                p = np.concatenate(lists) if lists else np.zeros(0, np.int64)
            else:
                p = nums(pr.find(q + "p"), np.int64)
                count = nums(pr.find(q + "vcount"), np.int64) if tag == "polylist" else np.full(len(p) // (3 * step), 3, np.int64)
            if not len(count) or "POSITION" not in inp:
                continue
            p = p[:int(count.sum()) * step].reshape(-1, step)

            def pull(sem, comp, p=p, inp=inp):
                if sem not in inp or inp[sem][1] is None:
                    return None
                off, s = inp[sem]
                return source(s, comp)[p[:, off]][:, :comp]

            pos, nrm, uv, col = pull("POSITION", 3), pull("NORMAL", 3), pull("TEXCOORD", 2), pull("COLOR", 3)
            begin = np.concatenate([[0], np.cumsum(count)[:-1]])
            tri, _o = triangulate(begin, count, pos)
            if uv is not None:
                uv = np.stack([uv[:, 0], 1 - uv[:, 1]], 1)
            c4 = None if col is None else srgb_colors((np.clip(col, 0, 1) * 255).astype(np.uint8))
            out.append((pr.get("material"), pos, nrm, uv, c4, tri, face_edges(begin, count, len(p)) if count.max() > 3 else None))
        return out

    def local(e) -> np.ndarray:
        m = np.eye(4)
        for c in e:
            t, v = c.tag[len(q):], None
            if t in ("matrix", "translate", "rotate", "scale"):
                v = nums(c)
            if t == "matrix":
                m = m @ v.reshape(4, 4)
            elif t == "translate":
                m = m @ trs_matrix(v, (0, 0, 0, 1), (1, 1, 1))
            elif t == "scale":
                m = m @ trs_matrix((0, 0, 0), (0, 0, 0, 1), v)
            elif t == "rotate":
                h = np.radians(v[3]) / 2
                ax = v[:3] / max(np.linalg.norm(v[:3]), 1e-12)
                m = m @ trs_matrix((0, 0, 0), (*(ax * np.sin(h)), np.cos(h)), (1, 1, 1))
        return m

    def walk(e, world, depth=0):
        if depth > 256:
            return
        world = world @ local(e)
        for c in e:
            t = c.tag[len(q):]
            if t == "node":
                walk(c, world, depth + 1)
            elif t == "instance_node" and ref(c.get("url")) is not None:
                walk(ref(c.get("url")), world, depth + 1)
            elif t in ("instance_geometry", "instance_controller"):
                g, w = ref(c.get("url")), world
                while g is not None and g.tag == q + "controller":       # 스킨은 묶은 자세 그대로 보여 준다
                    s = g.find(q + "skin")
                    if s is None:
                        g = None
                        break
                    bs = nums(s.find(q + "bind_shape_matrix"))
                    w = w @ bs.reshape(4, 4) if len(bs) == 16 else w
                    g = ref(s.get("source"))
                if g is None:
                    continue
                bind = {i.get("symbol"): (i.get("target") or "").lstrip("#") for i in c.iter(q + "instance_material")}
                b.meta["objects"] += 1
                gid = g.get("id")
                if gid not in cache:
                    cache[gid] = geometry(g)
                for sym, pos, nrm, uv, col, tri, edge in cache[gid]:
                    b.add(pos, tri, nrm=nrm, uv0=uv, col=col, mat=material(bind[sym]) if sym in bind else -1, edge=edge, world=w)

    scene = root.find(f"{q}scene/{q}instance_visual_scene")
    vs = ref(scene.get("url")) if scene is not None else next(root.iter(q + "visual_scene"), None)
    base = {"Z_UP": Z_UP, "X_UP": np.array([[0, -1, 0, 0], [1, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1.0]])}.get(up, np.eye(4))
    for n in vs if vs is not None else ():
        if n.tag == q + "node":
            walk(n, base)
    if not mats:
        b.note("no_material")
    return b
