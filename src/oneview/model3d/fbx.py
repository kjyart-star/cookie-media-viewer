"""FBX·OBJ 읽기(ufbx). 다각형 면 구조·재질·내장 텍스처·스킨·블렌드셰이프·여러 테이크.

OBJ 의 MTL 은 직접 찾아 넘긴다: 없다는 것을 화면에 알려야 하고, 파일에 적힌 경로를 ufbx 가 마음대로 열지 않게 하려고."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import ufbx

from .gltf import BAKE_BYTES, FPS
from .scene import GRAY, POINT, Builder, Model, ModelError, TextureFinder, face_edges, linear_colors, triangulate, trs_matrix

_UNITS = {1.0: "m", 0.01: "cm", 0.001: "mm", 0.0254: "in", 0.3048: "ft"}
_LCL = {"Lcl Translation", "Lcl Rotation", "Lcl Scaling"}
MORPH_BYTES = 256 * 1024 * 1024


def _ints(lst) -> np.ndarray:
    return np.fromiter(lst, np.uint32, len(lst))      # ufbx 의 정수 목록은 버퍼로 넘어오지 않는다(항목당 약 16ns)


def _mat4(m) -> np.ndarray:
    out = np.eye(4)
    out[:3] = np.array(m, np.float64).T
    return out


def _top4(n: int, vtx: np.ndarray, jnt: np.ndarray, w: np.ndarray, spare: int) -> tuple[np.ndarray, np.ndarray]:
    """정점마다 가장 센 관절 4개. 무게가 없는 정점은 spare(메시 노드)에 붙인다."""
    o = np.lexsort((-w, vtx))
    vtx, jnt, w = vtx[o], jnt[o], w[o]
    rank = np.arange(len(vtx)) - np.searchsorted(vtx, vtx)
    k = rank < 4
    j4, w4 = np.zeros((n, 4), np.uint16), np.zeros((n, 4), np.float32)
    j4[vtx[k], rank[k]], w4[vtx[k], rank[k]] = jnt[k], w[k]
    tot = w4.sum(1)
    none = tot < 1e-8
    j4[none, 0], w4[none, 0] = spare, 1
    return j4, w4 / np.where(none, 1, tot)[:, None]


def _utf8(raw: bytes) -> bytes:
    """옛 윈도우 프로그램이 CP949 로 저장한 OBJ·MTL 을 UTF-8 로. 그대로 넘기면 한글 이름이 모두 같은 깨진 글자가 되어 재질이 섞인다."""
    if raw.isascii():
        return raw
    for enc in ("utf-8", "cp949"):
        try:
            return raw.decode(enc).encode()
        except UnicodeDecodeError:
            pass
    return raw


class _Loader:
    def __init__(self, path: Path):
        self.path, self.finder = path, TextureFinder(path)
        opt = dict(target_axes=ufbx.axes_right_handed_y_up, generate_missing_normals=True, use_blender_pbr_material=True, evaluate_skinning=True,
                   geometry_transform_handling=ufbx.GeometryTransformHandling.HELPER_NODES, inherit_mode_handling=ufbx.InheritModeHandling.COMPENSATE,
                   load_external_files=False, ignore_missing_external_files=True)
        self.obj = path.suffix.lower() == ".obj"
        self.mtl = None
        data = path.read_bytes()                         # 경로 대신 내용을 넘긴다: 윈도우의 한글 경로를 라이브러리에 맡기지 않는다(시간은 같다)
        if self.obj:
            data = _utf8(data)
            opt |= {"file_format": ufbx.FileFormat.OBJ}
            self.mtl = self._find_mtl(data)
            if self.mtl:
                opt["obj_mtl_data"] = _utf8(Path(self.mtl).read_bytes())
        try:
            self.s = ufbx.load_memory(data, filename=str(path), **opt)
        except ufbx.UnsupportedVersionError as e:
            raise ModelError("version", str(e)) from None
        except (ufbx.UfbxError, OSError) as e:
            raise ModelError("bad", str(e)) from None
        st = self.s.settings
        unit = _UNITS.get(round(st.original_unit_meters, 6), "")
        self.b = Builder("OBJ" if self.obj else "FBX", unit or (f"{st.original_unit_meters:g} m" if st.original_unit_meters else ""))
        self.images: dict[int, int] = {}
        self.mats: dict[int, int] = {}
        self.pal: list[tuple[object, np.ndarray]] = [(None, np.eye(4))]
        self.at: dict[tuple, int] = {}
        self.morphs: list[tuple] = []                     # (조각, 채널들, 위치 차이)
        self.moves: dict[int, bool] = {}
        self.layers = [ly for a in self.s.anim_stacks for ly in a.layers]

    def _find_mtl(self, data: bytes) -> str | None:
        i = data.find(b"mtllib", 0, 1 << 20)
        names = [data[i + 6:i + 4096].split(b"\n", 1)[0].decode("utf-8", "replace").strip()] if i >= 0 else []
        return self.finder.find(*names, self.path.stem + ".mtl")

    # ---- 재질 ----
    def _image(self, t) -> int:
        if t.type != ufbx.TextureType.FILE and len(t.file_textures):
            t = t.file_textures[0]
        if t.element_id not in self.images:
            name = (t.relative_filename or t.filename or t.name).replace("\\", "/").rsplit("/", 1)[-1]
            if t.content:
                self.images[t.element_id] = self.b.image(name, blob=bytes(t.content), embedded=True)
            else:
                f = self.finder.find(t.relative_filename, t.filename, t.absolute_filename)
                self.images[t.element_id] = self.b.file_image(f, name)
        return self.images[t.element_id]

    def _tex(self, m) -> list | None:
        t = m.texture
        if t is None or not m.texture_enabled:
            return None
        xf = None
        if t.has_uv_transform:                           # 우리 uv 는 v 를 뒤집어 두었으므로 행렬도 그 좌표로 바꾼다
            c = t.uv_to_texture
            (a, d), (b, e), (tx, ty) = c.c0[:2], c.c1[:2], c.c3[:2]
            xf = (a, -b, b + tx, -d, e, 1 - e - ty)
        return self.b.tex_ref(self._image(t), 0, xf, (int(t.wrap_u), int(t.wrap_v)))

    def _material(self, m) -> int:
        if m.element_id not in self.mats:
            p = m.pbr
            tex = {"base": self._tex(p.base_color), "rough": self._tex(p.roughness), "metal": self._tex(p.metalness), "normal": self._tex(p.normal_map),
                   "emis": self._tex(p.emission_color), "occ": self._tex(p.ambient_occlusion), "opac": self._tex(p.opacity)}
            k = p.base_factor.value_vec4.x if p.base_factor.has_value else 1.0
            c = (1.0, 1.0, 1.0) if tex["base"] else (p.base_color.value_vec4[:3] if p.base_color.has_value else GRAY)
            a = p.opacity.value_vec4.x if p.opacity.has_value and not tex["opac"] else 1.0
            a = a if a > 0.004 else 1.0                  # 완전히 투명하다고 적힌 재질은 잘못 내보낸 것이 대부분이다
            ek = p.emission_factor.value_vec4.x if p.emission_factor.has_value else 1.0
            em = (1.0, 1.0, 1.0) if tex["emis"] else (p.emission_color.value_vec4[:3] if p.emission_color.has_value else (0, 0, 0))
            self.mats[m.element_id] = self.b.material(
                m.name, [k * v for v in c] + [a], 1.0 if tex["metal"] else (p.metalness.value_vec4.x if p.metalness.has_value else 0.0),
                1.0 if tex["rough"] else (p.roughness.value_vec4.x if p.roughness.has_value else 0.6), [ek * v for v in em],
                "blend" if a < 0.996 or tex["opac"] else "opaque", tex=tex)
        return self.mats[m.element_id]

    # ---- 움직임 ----
    def _moves(self, node) -> bool:
        """이 노드나 조상의 위치·회전·크기에 키가 있는가"""
        if node is None:
            return False
        k = node.element_id
        if k not in self.moves:
            self.moves[k] = any(p.prop_name in _LCL for ly in self.layers for p in ly.find_anim_props(node)) or self._moves(node.parent)
        return self.moves[k]

    def _slot(self, node, off: np.ndarray, key: tuple) -> int:
        if key not in self.at:
            self.at[key] = len(self.pal)
            self.pal.append((node, off))
            if len(self.pal) > 65535:
                raise ModelError("too_big", "관절 수")
        return self.at[key]

    # ---- 형태 ----
    def _mesh(self, m):
        nodes = [n for n in m.instances if n.visible] or list(m.instances)
        self.b.meta["objects"] += len(nodes)
        self.b.meta["verts"] += m.num_vertices * len(nodes)
        if not m.num_vertices or not nodes:
            return
        rigged = [d for d in m.skin_deformers if len(d.clusters)]
        channels = [c for d in m.blend_deformers for c in d.channels if c.target_shape is not None]
        moving_shape = [c for c in channels if any(ly.find_anim_props(c) for ly in self.layers)]
        skinned = bool(rigged) and any(self._moves(c.bone_node) for c in rigged[0].clusters)
        live = skinned or bool(moving_shape)
        deformed = not live and bool(rigged or channels)          # 멈춘 자세는 ufbx 가 계산해 둔 결과를 그대로 쓴다
        vp, vn, vu = (m.skinned_position if deformed else m.vertex_position), (m.skinned_normal if deformed else m.vertex_normal), m.vertex_uv
        if not m.num_faces:
            for n in nodes:
                self.b.add(np.asarray(m.vertices), kind=POINT, world=_mat4(n.geometry_to_world))
            return
        faces = np.asarray(m.faces)
        begin, count = faces[:, 0], faces[:, 1]
        pi = _ints(vp.indices)
        ni = _ints(vn.indices) if vn.exists else None
        ui = _ints(vu.indices) if vu.exists else None
        vc = m.vertex_color
        P = np.asarray(vp.values)
        corner = P[pi] if len(count) and not (count == 3).all() else P
        tri, owner = triangulate(begin, count, corner)
        edge = face_edges(begin, count, len(pi)) if len(count) and int(count.max()) > 3 else None
        shared = not vc.exists and (ni is None or np.array_equal(ni, pi)) and (ui is None or np.array_equal(ui, pi))
        if shared:                       # 모든 값의 번호가 같다(OBJ 의 a/a/a): 펼치지 않고 그대로
            pos, tri, edge = P, pi[tri], None if edge is None else pi[edge]
            nrm = np.asarray(vn.values) if ni is not None else None
            uv = np.asarray(vu.values) if ui is not None else None
            pick = slice(None)
        else:
            pos, pick = P[pi], pi
            nrm = np.asarray(vn.values)[ni] if ni is not None else None
            uv = np.asarray(vu.values)[ui] if ui is not None else None
        if uv is not None:
            uv = np.stack([uv[:, 0], 1 - uv[:, 1]], 1).astype(np.float32)
        col = linear_colors(np.asarray(vc.values)[_ints(vc.indices)]) if vc.exists else None
        fm = _ints(m.face_material) if len(m.materials) > 1 else None
        groups = [(0, tri)]
        if fm is not None and len(fm):
            tm = fm[owner]
            groups = [(int(k), tri[tm == k]) for k in np.unique(tm)]
        for n in nodes:
            kw, world = {}, _mat4(n.geometry_to_world)
            if skinned:
                kw = self._weights(m, rigged[0], n, pick)
                world = None
            elif live or self._moves(n):
                j = np.zeros((len(pos), 4), np.uint16)
                j[:, 0] = self._slot(n, _mat4(n.geometry_to_node), ("n", n.element_id))
                kw = {"jnt": j, "wgt": np.broadcast_to(np.float32((1, 0, 0, 0)), (len(pos), 4))}
                world = None
            elif deformed and not m.skinned_is_local:
                world = None
            mats = [self._material((n.materials if k < len(n.materials) else m.materials)[k]) if k < max(len(n.materials), len(m.materials)) else -1
                    for k, _t in groups]
            painted = all(x >= 0 and "base" in self.b.meta["materials"][x]["tex"] for x in mats)     # 텍스처가 있으면 정점색은 가림막 용도가 많다
            part = self.b.add(pos, [(x, t) for x, (_k, t) in zip(mats, groups)], nrm=nrm, uv0=uv, col=None if painted else col, world=world,
                              edge=edge, **kw)
            if moving_shape:
                self._morph(part, channels, m.num_vertices, pick)

    def _weights(self, m, d, node, pick) -> dict:
        vtx, jnt, w = [], [], []
        for c in d.clusters:
            if c.bone_node is None or not c.num_weights:
                continue
            s = self._slot(c.bone_node, _mat4(c.geometry_to_bone), ("c", c.element_id))
            v = _ints(c.vertices)
            vtx.append(v)
            jnt.append(np.full(len(v), s, np.uint32))
            w.append(np.fromiter(c.weights, np.float64, len(c.weights)))
        spare = self._slot(node, _mat4(node.geometry_to_node), ("n", node.element_id))
        j4, w4 = _top4(m.num_vertices, *(np.concatenate(x) if x else np.zeros(0, np.uint32) for x in (vtx, jnt, w)), spare)
        return {"jnt": j4[pick], "wgt": w4[pick].astype(np.float32)}

    def _morph(self, part: int, channels: list, nv: int, pick):
        n = nv if isinstance(pick, slice) else len(pick)
        if len(channels) * n * 12 > MORPH_BYTES:
            return
        dp = np.zeros((len(channels), n, 3), np.float32)
        for k, c in enumerate(channels):
            d = np.zeros((nv, 3), np.float32)
            d[_ints(c.target_shape.offset_vertices)] = np.asarray(c.target_shape.position_offsets)
            dp[k] = d[pick]
        self.morphs.append((part, channels, dp))

    def run(self) -> tuple[Model, object]:
        b = self.b
        for m in self.s.meshes:
            self._mesh(m)
        if not b._chunks:
            pts = [n.node_to_world.c3 for n in self.s.nodes if not n.is_root]
            if not pts:
                raise ModelError("empty")
            b.add(np.array(pts), kind=POINT)
            b.note("no_mesh", len(pts))
        moving = len(self.pal) > 1
        if moving:
            b.pal0 = np.stack([self._rest(n, off) for n, off in self.pal])
        if self.obj and not self.mtl:
            b.note("no_mtl")
        elif b.meta["tex_missing"]:
            b.note("tex_missing", b.meta["tex_missing"])
        out = b.finish()
        for part, channels, dp in self.morphs:
            k = len(out.meta["morphs"])
            out.meta["morphs"].append({"first": out.meta["first_vertex"][part], "count": dp.shape[1], "targets": dp.shape[0],
                                       "weights": [float(c.weight) for c in channels], "normals": False})
            out.arr[f"morph{k}"] = dp
        return out, (self.bake if moving else None)

    @staticmethod
    def _rest(node, off: np.ndarray) -> np.ndarray:
        return off if node is None else _mat4(node.node_to_world) @ off

    def bake(self) -> dict:
        chain: dict[int, tuple] = {}                      # 필요한 노드만 부모 먼저: element_id -> (노드, 부모 id)

        def need(n):
            if n is not None and n.element_id not in chain:
                need(n.parent)
                chain[n.element_id] = (n, n.parent.element_id if n.parent is not None else None)

        for n, _off in self.pal:
            need(n)
        anims, arr = [], {}
        stacks = [a for a in self.s.anim_stacks if a.time_end > a.time_begin]
        room = BAKE_BYTES / max(1, len(stacks))
        for a in stacks:
            dur = a.time_end - a.time_begin
            f = int(max(2, min(np.ceil(dur * FPS) + 1, room / (48 * len(self.pal)))))
            at = np.linspace(a.time_begin, a.time_end, f).tolist()
            w: dict[int, np.ndarray] = {}
            for k, (n, p) in chain.items():
                if any(q.prop_name in _LCL for ly in a.layers for q in ly.find_anim_props(n)):
                    tr = [n.evaluate_transform(a.anim, t) for t in at]
                    m = trs_matrix(np.array([x.translation for x in tr]), np.array([x.rotation for x in tr]), np.array([x.scale for x in tr]))
                else:
                    m = _mat4(n.node_to_parent)
                w[k] = m if p is None else w[p] @ m
            pal = np.empty((f, len(self.pal), 3, 4), np.float32)
            for j, (n, off) in enumerate(self.pal):
                pal[:, j] = off[:3] if n is None else (w[n.element_id] @ off)[..., :3, :]
            mw = None
            if self.morphs:
                mw = np.array([[c.evaluate_blend_weight(a.anim, t) for _p, cs, _d in self.morphs for c in cs] for t in at], np.float32)
            size = max(1e-9, float(np.abs(pal[0]).max()))
            if np.abs(pal - pal[0]).max() < 1e-5 * size and (mw is None or np.abs(mw - mw[0]).max() < 1e-4):
                continue                                  # 키는 있지만 실제로는 움직이지 않는 테이크
            k = len(anims)
            arr[f"pal{k}"] = pal
            if mw is not None:
                arr[f"mw{k}"] = mw
            anims.append({"name": a.name, "duration": dur, "frames": f})
        return {"anims": anims, "arr": arr}


def load(path: Path):
    return _Loader(path).run()
