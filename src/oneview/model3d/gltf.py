"""glTF 2.0 / GLB 읽기(numpy). 양자화·WebP·텍스처 변환·Draco(DracoPy 가 있을 때)·스킨·모프·애니메이션.
GLB 는 mmap 으로 열어 형태 자료만 읽고, 텍스처는 파일 안 자리만 넘긴다."""
from __future__ import annotations

import base64
import json
import mmap
import os
import struct
import urllib.parse
from pathlib import Path

import numpy as np

from .scene import LINE, POINT, TRI, Builder, Model, ModelError, skin, trs_matrix

FPS = 30.0                          # 애니메이션을 굽는 간격
BAKE_BYTES = 96 * 1024 * 1024       # 구운 행렬 전체 한도(넘으면 간격을 늘린다)
_DT = {5120: "<i1", 5121: "<u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
_NORM = {5120: 127.0, 5121: 255.0, 5122: 32767.0, 5123: 65535.0}
_N = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}
_WRAP = {10497: 0, 33071: 1, 33648: 2}
_MESHOPT = ("EXT_meshopt_compression", "KHR_meshopt_compression", "MESHOPT_compression")


class _Doc:
    def __init__(self, path: Path):
        self.path = path
        with path.open("rb") as f:
            size = os.fstat(f.fileno()).st_size
            if size < 12:
                raise ModelError("bad", "너무 짧음")
            self.data = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        self.bin = (0, 0)
        if self.data[:4] == b"glTF":
            if struct.unpack("<I", self.data[4:8])[0] != 2:
                raise ModelError("version", "glTF 1.0")
            o, raw = 12, None
            while o + 8 <= size:
                n, kind = struct.unpack("<II", self.data[o:o + 8])
                if kind == 0x4E4F534A and raw is None:
                    raw = self.data[o + 8:o + 8 + n]
                elif kind == 0x004E4942 and not self.bin[1]:
                    self.bin = (o + 8, min(n, size - o - 8))
                o += 8 + n
        else:
            raw = self.data[:]
        try:
            self.j = json.loads(raw)
            ver = str(self.j["asset"]["version"])
        except Exception as e:  # noqa: BLE001
            raise ModelError("bad", f"JSON: {e}") from None
        if not ver.startswith("2"):
            raise ModelError("version", f"glTF {ver}")
        self._buf: dict[int, memoryview] = {}

    def get(self, key: str) -> list:
        return self.j.get(key) or []

    def _file(self, uri: str) -> Path:
        if "://" in uri or uri.startswith(("//", "\\\\")):
            raise ModelError("missing", uri)
        return self.path.parent / urllib.parse.unquote(uri)

    def buffer(self, i: int) -> memoryview:
        if i not in self._buf:
            uri = self.get("buffers")[i].get("uri")
            if uri is None:
                o, n = self.bin
                self._buf[i] = memoryview(self.data)[o:o + n]
            elif uri.startswith("data:"):
                self._buf[i] = memoryview(base64.b64decode(uri.split(",", 1)[1]))
            else:
                try:
                    self._buf[i] = memoryview(self._file(uri).read_bytes())
                except OSError as e:
                    raise ModelError("missing", str(e)) from None
        return self._buf[i]

    def view(self, i: int) -> tuple[memoryview, int, int, int]:
        """(버퍼, 시작, 길이, 간격)"""
        v = self.get("bufferViews")[i]
        if any(e in v.get("extensions", {}) for e in _MESHOPT):
            raise ModelError("compressed", "meshopt")
        return self.buffer(v["buffer"]), v.get("byteOffset", 0), v["byteLength"], v.get("byteStride", 0)

    def _read(self, view: int, off: int, dt: str, n: int, comp: int) -> np.ndarray:
        buf, o, _len, stride = self.view(view)
        size = np.dtype(dt).itemsize
        try:
            return np.ndarray((n, comp), dt, buf, o + off, (stride or size * comp, size))
        except (TypeError, ValueError) as e:
            raise ModelError("bad", f"버퍼 범위: {e}") from None

    def accessor(self, i: int, real: bool = True) -> np.ndarray:
        """(개수, 성분). real 이면 float32 로(정규화 정수는 풀어서)"""
        a = self.get("accessors")[i]
        ct, n, comp = a["componentType"], a["count"], _N[a["type"]]
        if "bufferView" in a:
            out = self._read(a["bufferView"], a.get("byteOffset", 0), _DT[ct], n, comp)
        else:
            if n * comp > 1 << 28:
                raise ModelError("bad", "빈 접근자가 너무 큼")
            out = np.zeros((n, comp), _DT[ct])
        s = a.get("sparse")
        if s:
            out = out.copy()
            ii, vv = s["indices"], s["values"]
            at = self._read(ii["bufferView"], ii.get("byteOffset", 0), _DT[ii["componentType"]], s["count"], 1)[:, 0]
            if len(at) and int(at.max()) >= n:
                raise ModelError("bad", "sparse 범위")
            out[at] = self._read(vv["bufferView"], vv.get("byteOffset", 0), _DT[ct], s["count"], comp)
        return _real(out, ct, a.get("normalized")) if real else out


def _real(x: np.ndarray, ct: int, normalized) -> np.ndarray:
    if normalized and ct in _NORM:
        return np.maximum(x.astype(np.float32) / _NORM[ct], -1.0)
    return x.astype(np.float32)


def _local(n: dict) -> np.ndarray:
    if "matrix" in n:
        return np.array(n["matrix"], np.float64).reshape(4, 4).T
    return trs_matrix(n.get("translation", (0, 0, 0)), n.get("rotation", (0, 0, 0, 1)), n.get("scale", (1, 1, 1)))


def _order(d: _Doc) -> tuple[list[int], dict[int, int]]:
    """장면의 노드를 부모 먼저 순서로. 잘못된 파일의 순환은 한 번만 들른다."""
    nodes, scenes = d.get("nodes"), d.get("scenes")
    if scenes:
        roots = scenes[min(d.j.get("scene", 0), len(scenes) - 1)].get("nodes", [])
    else:
        kids = {c for n in nodes for c in n.get("children", [])}
        roots = [i for i in range(len(nodes)) if i not in kids]
    out, parent, stack = [], {}, [(r, -1) for r in reversed(roots)]
    while stack:
        i, p = stack.pop()
        if i in parent or not 0 <= i < len(nodes):
            continue
        parent[i] = p
        out.append(i)
        stack += [(c, i) for c in reversed(nodes[i].get("children", []))]
    return out, parent


class _Loader:
    turn = np.eye(4)               # 맨 위 노드에 곱하는 방향 보정

    def __init__(self, path: Path):
        self.d = d = _Doc(path)
        self.b = Builder("GLB" if path.suffix.lower() == ".glb" else "GLTF", "m")
        self.nodes = d.get("nodes")
        self.order, self.parent = _order(d)
        self.local = {i: _local(self.nodes[i]) for i in self.order}
        if "VRM" in d.j.get("extensions", {}):       # VRM 0.x 는 뒤(-Z)를 보고 있다: 앞으로 돌린다
            for i in self.order:
                if self.parent[i] < 0:
                    self.turn = np.diag([-1.0, 1, -1, 1])
                    self.local[i] = self.turn @ self.local[i]
        self.world: dict[int, np.ndarray] = {}
        for i in self.order:
            p = self.parent[i]
            self.world[i] = self.local[i] if p < 0 else self.world[p] @ self.local[i]
        moved = {c["target"].get("node") for a in d.get("animations") for c in a.get("channels", []) if c["target"].get("path") != "weights"}
        self.morphed = {c["target"].get("node") for a in d.get("animations") for c in a.get("channels", []) if c["target"].get("path") == "weights"}
        self.dynamic: set[int] = set()              # 스스로 또는 조상이 움직이는 노드
        for i in self.order:
            if i in moved or self.parent[i] in self.dynamic:
                self.dynamic.add(i)
        self.pal: list[tuple[int, np.ndarray]] = [(-1, np.eye(4))]     # (노드, 뒤에 곱할 행렬). 0번 = 움직이지 않음
        self._skin_at: dict[int, int] = {}
        self._node_at: dict[int, int] = {}
        self.morphs: list[tuple] = []               # (조각, 노드, 위치 차이(T,n,3), 법선 차이 | None)
        self._images: dict[int, int] = {}
        self.mats = [self._material(m) for m in d.get("materials")]

    # ---- 재질 ----
    def _image(self, i: int) -> int:
        if i not in self._images:
            im = self.d.get("images")[i]
            name, uri = im.get("name", ""), im.get("uri")
            if im.get("mimeType") == "image/ktx2" or (uri or "").lower().endswith(".ktx2"):
                self.b.note("tex_format")
                k = self.b.image(name)
            elif "bufferView" in im:
                _buf, o, n, _s = self.d.view(im["bufferView"])
                if self.d.get("buffers")[self.d.get("bufferViews")[im["bufferView"]]["buffer"]].get("uri") is None:
                    k = self.b.image(name, (self.d.path, self.d.bin[0] + o, n), embedded=True)
                else:
                    k = self.b.image(name, blob=bytes(_buf[o:o + n]), embedded=True)
            elif uri and uri.startswith("data:"):
                k = self.b.image(name, blob=base64.b64decode(uri.split(",", 1)[1]), embedded=True)
            else:
                f = self.d._file(uri) if uri else None
                k = self.b.file_image(str(f) if f and f.is_file() else None, name or (uri or ""))
            self._images[i] = k
        return self._images[i]

    def _tex(self, info: dict | None) -> list | None:
        if not info or "index" not in info:
            return None
        t = self.d.get("textures")[info["index"]]
        ext = t.get("extensions", {})
        src = ext.get("EXT_texture_webp", {}).get("source", t.get("source", ext.get("KHR_texture_basisu", {}).get("source")))
        if src is None:
            return None
        s = self.d.get("samplers")[t["sampler"]] if "sampler" in t else {}
        x = info.get("extensions", {}).get("KHR_texture_transform")
        uvset, xf = info.get("texCoord", 0), None
        if x:
            (tx, ty), (sx, sy), r = x.get("offset", (0, 0)), x.get("scale", (1, 1)), x.get("rotation", 0.0)
            c, n = float(np.cos(r)), float(np.sin(r))
            xf, uvset = (c * sx, n * sy, tx, -n * sx, c * sy, ty), x.get("texCoord", uvset)
        return self.b.tex_ref(self._image(src), uvset, xf, (_WRAP.get(s.get("wrapS"), 0), _WRAP.get(s.get("wrapT"), 0)),
                              s.get("magFilter") == 9728)

    def _material(self, m: dict) -> int:
        p, e = m.get("pbrMetallicRoughness", {}), m.get("extensions", {})
        base, metal, rough = list(p.get("baseColorFactor", (1, 1, 1, 1))), p.get("metallicFactor", 1.0), p.get("roughnessFactor", 1.0)
        mr = self._tex(p.get("metallicRoughnessTexture"))
        tex = {"base": self._tex(p.get("baseColorTexture")), "rough": mr, "metal": mr, "normal": self._tex(m.get("normalTexture")),
               "emis": self._tex(m.get("emissiveTexture")), "occ": self._tex(m.get("occlusionTexture"))}
        sg = e.get("KHR_materials_pbrSpecularGlossiness")
        if sg:                                       # 옛 방식 재질: 반사색은 버리고 색·매끈함만 옮긴다
            base, metal, rough = list(sg.get("diffuseFactor", (1, 1, 1, 1))), 0.0, 1 - sg.get("glossinessFactor", 1.0) * 0.6
            tex |= {"base": self._tex(sg.get("diffuseTexture")), "rough": None, "metal": None}
        k = e.get("KHR_materials_emissive_strength", {}).get("emissiveStrength", 1.0)
        alpha = {"MASK": "mask", "BLEND": "blend"}.get(m.get("alphaMode"), "opaque")
        glass = e.get("KHR_materials_transmission", {}).get("transmissionFactor", 0.0)
        if glass > 0 and alpha == "opaque":          # 유리: 굴절은 하지 않고 비쳐 보이게만
            alpha, base[3] = "blend", base[3] * (1 - 0.75 * glass)
        return self.b.material(m.get("name", ""), base, metal, rough, [k * v for v in m.get("emissiveFactor", (0, 0, 0))], alpha,
                               m.get("alphaCutoff", 0.5), m.get("doubleSided", False), "KHR_materials_unlit" in e,
                               m.get("normalTexture", {}).get("scale", 1.0), m.get("occlusionTexture", {}).get("strength", 1.0), tex)

    # ---- 형태 ----
    def _draco(self, pr: dict) -> tuple[dict, np.ndarray]:
        try:
            import DracoPy
        except ImportError:
            raise ModelError("compressed", "draco") from None
        x = pr["extensions"]["KHR_draco_mesh_compression"]
        buf, o, n, _s = self.d.view(x["bufferView"])
        try:
            m = DracoPy.decode(bytes(buf[o:o + n]))
        except Exception as e:  # noqa: BLE001
            raise ModelError("bad", f"draco: {e}") from None
        by = {a["unique_id"]: a["data"] for a in m.attributes}
        out = {}
        for name, uid in x["attributes"].items():
            if uid in by:
                a = self.d.get("accessors")[pr["attributes"][name]]
                out[name] = _real(by[uid], a["componentType"], a.get("normalized") and by[uid].dtype.kind in "iu")
        return out, m.faces.ravel()

    def _palette(self, node: int, off: np.ndarray) -> int:
        self.pal.append((node, off))
        if len(self.pal) > 65535:
            raise ModelError("too_big", "관절 수")
        return len(self.pal) - 1

    def _node(self, i: int):
        n = self.nodes[i]
        mesh = self.d.get("meshes")[n["mesh"]]
        weights = n.get("weights") or mesh.get("weights") or []
        self.b.meta["objects"] += 1
        for pr in mesh.get("primitives", []):
            at, mode = pr.get("attributes", {}), pr.get("mode", 4)
            if "POSITION" not in at:
                continue
            idx = None
            if "KHR_draco_mesh_compression" in pr.get("extensions", {}):
                g, idx = self._draco(pr)
            else:
                g = {k: self.d.accessor(v) for k, v in at.items() if k in ("POSITION", "NORMAL", "TEXCOORD_0", "TEXCOORD_1", "COLOR_0")}
                if "indices" in pr:
                    idx = self.d.accessor(pr["indices"], real=False)[:, 0]
            if "JOINTS_0" in at and "WEIGHTS_0" in at and "skin" in n:
                g.setdefault("JOINTS_0", self.d.accessor(at["JOINTS_0"], real=False))
                g.setdefault("WEIGHTS_0", self.d.accessor(at["WEIGHTS_0"]))
            pos, nrm = g["POSITION"], g.get("NORMAL")
            kind, idx = _topology(mode, idx, len(pos))
            if not len(idx):
                continue
            col = g.get("COLOR_0")
            if col is not None:
                c = np.full((len(col), 4), 65535, np.uint16)
                c[:, :col.shape[1]] = (np.clip(col, 0, 1) * 65535).round()
                col = c
            keep = None
            targets = pr.get("targets") or []
            if targets:
                dp = np.stack([self.d.accessor(t["POSITION"]) if "POSITION" in t else np.zeros_like(pos) for t in targets])
                dn = np.stack([self.d.accessor(t["NORMAL"]) for t in targets]) if nrm is not None and all("NORMAL" in t for t in targets) else None
                w = np.zeros(len(targets), np.float32)
                w[:min(len(w), len(weights))] = weights[:len(w)]
                if i in self.morphed:
                    keep = (dp, dn, w)
                elif w.any():
                    pos = pos + np.tensordot(w, dp, 1).astype(np.float32)
                    nrm = nrm + np.tensordot(w, dn, 1).astype(np.float32) if dn is not None else nrm
            kw = {"uv0": g.get("TEXCOORD_0"), "uv1": g.get("TEXCOORD_1"), "col": col, "kind": kind,
                  "mat": self.mats[pr["material"]] if 0 <= pr.get("material", -1) < len(self.mats) else -1}
            if "JOINTS_0" in g and "WEIGHTS_0" in g:
                part = self._skinned(n["skin"], pos, nrm, g["JOINTS_0"].astype(np.int64), g["WEIGHTS_0"], idx, kw, keep is not None)
            elif i in self.dynamic or keep is not None:
                if i not in self._node_at:
                    self._node_at[i] = self._palette(i, np.eye(4))
                j = np.zeros((len(pos), 4), np.uint16)
                j[:, 0] = self._node_at[i]
                part = self.b.add(pos, idx, nrm=nrm, jnt=j, wgt=np.broadcast_to(np.float32((1, 0, 0, 0)), (len(pos), 4)), **kw)
            else:
                part = self.b.add(pos, idx, nrm=nrm, world=self.world[i], **kw)
            if keep:
                self.morphs.append((part, i, *keep))

    def _skinned(self, s: int, pos, nrm, jnt, wgt, idx, kw, force: bool) -> int:
        sk = self.d.get("skins")[s]
        joints = sk["joints"]
        wgt = np.maximum(np.nan_to_num(wgt), 0)
        tot = wgt.sum(1, keepdims=True)
        wgt = np.where(tot > 1e-8, wgt / np.maximum(tot, 1e-8), np.float32((1, 0, 0, 0)))
        jnt = np.where(jnt < len(joints), jnt, 0)
        if s not in self._skin_at:
            ibm = (self.d.accessor(sk["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1).astype(np.float64)
                   if "inverseBindMatrices" in sk else np.broadcast_to(np.eye(4), (len(joints), 4, 4)))
            if len(ibm) < len(joints):
                raise ModelError("bad", "뼈 행렬 수")
            self._skin_at[s] = len(self.pal)
            for k, j in enumerate(joints):
                self._palette(j if j in self.world else -1, ibm[k])
        at = self._skin_at[s]
        if force or any(j in self.dynamic for j in joints):
            return self.b.add(pos, idx, nrm=nrm, jnt=jnt + at, wgt=wgt, **kw)
        pal = np.stack([self._rest(k) for k in range(at, at + len(joints))])
        return self.b.add(skin(pos, jnt, wgt, pal), idx, nrm=None if nrm is None else skin(nrm, jnt, wgt, pal, vec=True), **kw)

    def _rest(self, k: int) -> np.ndarray:
        node, off = self.pal[k]
        return off if node < 0 else self.world[node] @ off

    def run(self) -> tuple[Model, object]:
        for i in self.order:
            if "mesh" in self.nodes[i]:
                self._node(i)
        if not self.b._chunks and self.order:         # 형태 없이 뼈대·동작만 든 파일: 관절 자리를 점으로
            for i in self.order:
                j = np.array([[self._palette(i, np.eye(4)), 0, 0, 0]], np.uint16)
                self.b.add(np.zeros((1, 3)), jnt=j, wgt=np.float32([[1, 0, 0, 0]]), kind=POINT)
            self.b.note("no_mesh", len(self.order))
        moving = any(c["jnt"] is not None for c in self.b._chunks)
        if moving:
            self.b.pal0 = np.stack([self._rest(k) for k in range(len(self.pal))])
        if self.b.meta["images"] and self.b.meta["tex_missing"]:
            self.b.note("tex_missing", self.b.meta["tex_missing"])
        m = self.b.finish()
        for part, _node, dp, dn, w in self.morphs:
            k = len(m.meta["morphs"])
            m.meta["morphs"].append({"first": m.meta["first_vertex"][part], "count": dp.shape[1], "targets": dp.shape[0],
                                     "weights": [float(x) for x in w], "normals": dn is not None})
            m.arr[f"morph{k}"] = dp.astype(np.float32)
            if dn is not None:
                m.arr[f"morphn{k}"] = dn.astype(np.float32)
        return m, (self.bake if moving else None)

    # ---- 애니메이션 ----
    def bake(self) -> dict:
        """모든 동작을 일정 간격의 관절 행렬(프레임, P, 3, 4)과 모프 값(프레임, 모프 수 합)으로 굽는다."""
        anims, arr = [], {}
        todo = [a for a in self.d.get("animations") if a.get("channels")]
        room = BAKE_BYTES / max(1, len(todo))
        for a in todo:
            smp = a.get("samplers", [])
            times = {c["sampler"]: self.d.accessor(smp[c["sampler"]]["input"])[:, 0] for c in a["channels"]}
            dur = max((float(t[-1]) for t in times.values() if len(t)), default=0.0)
            if not dur > 0:
                continue
            f = int(max(2, min(np.ceil(dur * FPS) + 1, room / (48 * len(self.pal)))))
            at = np.linspace(0, dur, f)
            tr: dict[int, dict[str, np.ndarray]] = {}
            for c in a["channels"]:
                s, node = smp[c["sampler"]], c["target"].get("node")
                if node in self.local:
                    v = self.d.accessor(s["output"])
                    tr.setdefault(node, {})[c["target"]["path"]] = _sample(times[c["sampler"]], v, at, s.get("interpolation", "LINEAR"),
                                                                           c["target"]["path"])
            w: dict[int, np.ndarray] = {}
            for i in self.order:
                m = self.local[i]
                if i in tr and tr[i].keys() & {"translation", "rotation", "scale"}:
                    n = self.nodes[i]
                    m = trs_matrix(tr[i].get("translation", n.get("translation", (0, 0, 0))), tr[i].get("rotation", n.get("rotation", (0, 0, 0, 1))),
                                   tr[i].get("scale", n.get("scale", (1, 1, 1))))
                    m = self.turn @ m if self.parent[i] < 0 else m
                p = self.parent[i]
                w[i] = m if p < 0 else w[p] @ m
            k = len(anims)
            pal = np.empty((f, len(self.pal), 3, 4), np.float32)
            for j, (node, off) in enumerate(self.pal):
                pal[:, j] = off[:3] if node < 0 else (w[node] @ off)[..., :3, :]
            arr[f"pal{k}"] = pal
            if self.morphs:
                arr[f"mw{k}"] = np.concatenate([
                    np.asarray(tr.get(node, {}).get("weights", np.broadcast_to(w0, (f, len(w0)))), np.float32).reshape(f, len(w0))
                    for _p, node, _dp, _dn, w0 in self.morphs], 1)
            anims.append({"name": a.get("name", ""), "duration": dur, "frames": f})
        return {"anims": anims, "arr": arr}


def _topology(mode: int, idx, n: int) -> tuple[int, np.ndarray]:
    idx = np.arange(n, dtype=np.uint32) if idx is None else np.asarray(idx).astype(np.uint32)
    if mode == 4:
        return TRI, idx[:len(idx) // 3 * 3]
    if mode == 5 and len(idx) >= 3:
        t = np.stack([idx[:-2], idx[1:-1], idx[2:]], 1)
        t[1::2] = t[1::2][:, [1, 0, 2]]
        return TRI, t.ravel()
    if mode == 6 and len(idx) >= 3:
        return TRI, np.stack([np.broadcast_to(idx[0], len(idx) - 2), idx[1:-1], idx[2:]], 1).ravel()
    if mode == 0:
        return POINT, idx
    if mode == 1:
        return LINE, idx[:len(idx) // 2 * 2]
    if mode in (2, 3) and len(idx) >= 2:
        s = np.stack([idx[:-1], idx[1:]], 1).ravel()
        return LINE, np.concatenate([s, idx[[-1, 0]]]) if mode == 2 else s
    return TRI, idx[:0]


def _sample(t: np.ndarray, v: np.ndarray, at: np.ndarray, how: str, path: str) -> np.ndarray:
    """키 (n,) 와 값 -> 시각 at 에서의 값. CUBICSPLINE 은 값이 (들어오는 기울기, 값, 나가는 기울기) 순"""
    n = len(t)
    cubic = how == "CUBICSPLINE"
    v = v.reshape(n * (3 if cubic else 1), -1) if path == "weights" else v
    if path == "weights" and cubic:
        v = v.reshape(n, 3, -1)
    elif cubic:
        v = v.reshape(n, 3, v.shape[-1])
    v = v.astype(np.float64)
    if n == 1:
        return np.broadcast_to(v[0, 1] if cubic else v[0], (len(at), v.shape[-1]))
    k = np.clip(np.searchsorted(t, at, "right") - 1, 0, n - 2)
    dt = np.maximum(t[k + 1] - t[k], 1e-9)
    u = np.clip((at - t[k]) / dt, 0, 1)[:, None]
    if how == "STEP":
        return np.where(u >= 1, v[k + 1], v[k])
    if cubic:
        d, (p0, m0, p1, m1) = dt[:, None], (v[k, 1], v[k, 2], v[k + 1, 1], v[k + 1, 0])
        u2, u3 = u * u, u * u * u
        return (2 * u3 - 3 * u2 + 1) * p0 + d * (u3 - 2 * u2 + u) * m0 + (3 * u2 - 2 * u3) * p1 + d * (u3 - u2) * m1
    a, b = v[k], v[k + 1]
    if path == "rotation":
        b = np.where((a * b).sum(1, keepdims=True) < 0, -b, b)     # 가까운 쪽으로 돈다
    return a * (1 - u) + b * u


def load(path: Path):
    return _Loader(path).run()
