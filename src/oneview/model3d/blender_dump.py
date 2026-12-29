"""Blender 가 창 없이 실행하는 스크립트: .blend 를 열어 지금 프레임의 모습(모디파이어 적용)을 우리 형식으로 저장한다.
실행은 blend.py 의 convert() 만 한다: Blender -b --factory-startup --disable-autoexec ... --python 이 파일 -- 입력.blend 출력

파일 안 스크립트는 실행하지 않는다(--disable-autoexec 에 더해 use_scripts=False). 사용자 설정·애드온은 읽지 않는다(--factory-startup)."""
import os
import sys
import time


def mark(stage):
    """단계가 끝난 시각. blend.py 의 stages() 가 읽어 앱 기록에 남긴다(느린 PC 에서 어디가 느린지 보려고)."""
    print(f"CMV {stage} {time.time():.3f}", flush=True)


mark("start")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bpy  # noqa: E402
import numpy as np  # noqa: E402
import scene as S  # noqa: E402
import wire  # noqa: E402


def image_of(sock, depth=0, seen=None):
    """소켓에 이어진 첫 이미지 텍스처의 그림(사이에 낀 색 보정 노드는 건너뛴다)"""
    if depth > 8:
        return None
    seen = set() if seen is None else seen        # 그림이 없다고 이미 확인한 (노드, 깊이): 갈라졌다 모이는 노드에서 걸리는 시간이 깊이마다 몇 배씩 늘지 않게
    for ln in sock.links:
        n = ln.from_node
        if n.type == "TEX_IMAGE":
            return n.image
        if (n.name, depth) in seen:
            continue
        seen.add((n.name, depth))
        for i in n.inputs:
            r = image_of(i, depth + 1, seen) if i.is_linked else None
            if r is not None:
                return r
    return None


def pull(seq, name, n, dt):
    a = np.empty(n, dt)
    seq.foreach_get(name, a)
    return a


class Dump:
    def __init__(self):
        u = bpy.context.scene.unit_settings
        self.b = S.Builder("BLEND", {1.0: "m", 0.01: "cm", 0.001: "mm"}.get(round(u.scale_length, 6), "m") if u.system != "NONE" else "")
        self.mats, self.imgs, self.geo = {}, {}, {}
        self.finder = S.TextureFinder(S.Path(bpy.data.filepath))
        self.sec = {"mesh": 0.0, "material": 0.0}            # 「shape」 안에서 걸린 시간(기록용). material 에는 그림 파일 찾기도 들어간다

    def image(self, im):
        if im is None or im.source not in ("FILE", "TILED"):
            return None
        if im.name_full not in self.imgs:
            if im.packed_file is not None:
                k = self.b.image(im.name, blob=bytes(im.packed_file.data), embedded=True)
            else:
                p = bpy.path.abspath(im.filepath, library=im.library).replace("<UDIM>", "1001")
                k = self.b.file_image(self.finder.find(p), im.name)
            self.imgs[im.name_full] = k
        return self.b.tex_ref(self.imgs[im.name_full])

    def material(self, m) -> int:
        if m is None:
            return -1
        if m.name_full in self.mats:
            return self.mats[m.name_full]
        kw = {"base": tuple(m.diffuse_color), "metal": m.metallic, "rough": m.roughness}
        out = m.node_tree.get_output_node("ALL") if m.use_nodes and m.node_tree else None
        shader = out.inputs["Surface"].links[0].from_node if out and out.inputs["Surface"].is_linked else None
        if shader is not None and shader.type != "BSDF_PRINCIPLED":           # 섞기 노드 등: 안에서 기본 재질을 찾는다
            shader = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), shader)
        if shader is not None:
            def val(names, d=None):
                s = next((shader.inputs[n] for n in names if n in shader.inputs), None)
                if s is None:
                    return d, None
                v = getattr(s, "default_value", d)
                return (tuple(v) if hasattr(v, "__len__") else v), (self.image(image_of(s)) if s.is_linked else None)

            c, ct = val(("Base Color", "Color"), kw["base"])
            r, rt = val(("Roughness",), 0.5)
            me, mt = val(("Metallic",), 0.0)
            a, at = val(("Alpha",), 1.0)
            e, et = val(("Emission Color", "Emission"), (0, 0, 0, 1))
            ek, _x = val(("Emission Strength",), 1.0 if shader.type == "EMISSION" else 0.0)
            tr, _y = val(("Transmission Weight", "Transmission"), 0.0)
            _n, nt = val(("Normal",))
            if shader.type == "EMISSION":
                e, et = c, ct
            if at is not None and ct is not None and at[0] == ct[0]:
                at = None                                        # 색 그림의 알파를 그대로 쓰는 흔한 연결
                a, soft = 1.0, True
            else:
                soft = at is not None
            a = a * (1 - 0.75 * tr) if tr else a
            kw = {"base": (*((1, 1, 1) if ct else c[:3]), a), "metal": 1.0 if mt else me, "rough": 1.0 if rt else r,
                  "emis": [ek * v for v in ((1, 1, 1) if et else e[:3])], "alpha": "mask" if soft else "blend" if a < 0.996 else "opaque",
                  "two_sided": not m.use_backface_culling,
                  "tex": {"base": ct, "rough": rt, "metal": mt, "normal": nt, "emis": et if ek else None, "opac": at}}
        self.mats[m.name_full] = self.b.material(m.name, **kw)
        return self.mats[m.name_full]

    def mesh(self, ob):
        me = ob.to_mesh()
        if me is None or not len(me.loops):
            v = None
            if me is not None and len(me.vertices) and not len(me.polygons):
                v = np.empty(len(me.vertices) * 3, np.float32)
                me.vertices.foreach_get("co", v)
            ob.to_mesh_clear()
            return None if v is None else {"points": v.reshape(-1, 3)}
        split = hasattr(me, "calc_normals_split")                # 4.0 이하. 3.6·4.0 에도 corner_normals 가 있지만 계산 전에는 비어 있어 읽다가 멈춘다
        if split:
            me.calc_normals_split()
        me.calc_loop_triangles()
        nl, nt, npoly = len(me.loops), len(me.loop_triangles), len(me.polygons)
        begin = pull(me.polygons, "loop_start", npoly, np.int32)
        corner = me.attributes.get(".corner_vert")
        if corner is not None:                                   # 3.6~: 속성은 통째로 복사된다(옛 이름으로 읽으면 하나씩 불러 훨씬 느리다)
            vi = pull(corner.data, "value", nl, np.int32)
            count = np.diff(begin, append=np.int32(nl))
            fm = me.attributes.get("material_index")             # 없으면 모두 0 번
            tm = np.repeat(pull(fm.data, "value", npoly, np.int32) if fm is not None else np.zeros(npoly, np.int32), count - 2)
        else:
            vi = pull(me.loops, "vertex_index", nl, np.int32)
            count = pull(me.polygons, "loop_total", npoly, np.int32)
            tm = pull(me.loop_triangles, "material_index", nt, np.int32)
        tri = pull(me.loop_triangles, "loops", nt * 3, np.int32).astype(np.uint32, copy=False).reshape(-1, 3)
        g = {"pos": pull(me.vertices, "co", len(me.vertices) * 3, np.float32).reshape(-1, 3)[vi],
             "nrm": (pull(me.loops, "normal", nl * 3, np.float32) if split
                     else pull(me.corner_normals, "vector", nl * 3, np.float32)).reshape(-1, 3),
             "groups": [(int(k), tri[tm == k]) for k in np.unique(tm)], "nv": len(me.vertices), "uv": None, "edge": None}
        if count.max() > 3:
            g["edge"] = S.face_edges(begin, count, nl)
        layer = me.uv_layers.active
        if layer is not None:
            uv = (pull(layer.uv, "vector", nl * 2, np.float32) if hasattr(layer, "uv") else pull(layer.data, "uv", nl * 2, np.float32)).reshape(-1, 2)
            g["uv"] = np.stack([uv[:, 0], 1 - uv[:, 1]], 1)
        ob.to_mesh_clear()
        return g

    def run(self):
        b = self.b
        for inst in bpy.context.evaluated_depsgraph_get().object_instances:
            ob = inst.object
            if ob.type not in ("MESH", "CURVE", "SURFACE", "FONT", "META") or not inst.show_self or ob.display_type in ("BOUNDS", "WIRE"):
                continue
            key = (ob.data.name_full if not ob.modifiers else ob.name_full, ob.type, tuple(s.material.name_full if s.material else "" for s in ob.material_slots))
            if key not in self.geo:
                t = time.perf_counter()
                self.geo[key] = self.mesh(ob)
                self.sec["mesh"] += time.perf_counter() - t
            g = self.geo[key]
            if g is None:
                continue
            w = S.Z_UP @ np.array(inst.matrix_world)
            if "points" in g:
                b.add(g["points"], kind=S.POINT, world=w)
                continue
            t = time.perf_counter()
            mats = [self.material(s.material) for s in ob.material_slots] or [-1]
            self.sec["material"] += time.perf_counter() - t
            b.meta["objects"] += 1
            b.meta["verts"] += g["nv"]
            b.add(g["pos"], [(mats[min(k, len(mats) - 1)], t) for k, t in g["groups"]], nrm=g["nrm"], uv0=g["uv"], edge=g["edge"], world=w)
        if not b._chunks:                                    # 카메라·엠프티만 있는 파일: 그 자리를 점으로
            at = [S.Z_UP[:3, :3] @ np.array(o.matrix_world.translation) for o in bpy.context.scene.objects if o.type in ("EMPTY", "CAMERA", "ARMATURE")]
            if at:
                b.add(np.array(at), kind=S.POINT)
                b.note("no_mesh", len(at))
        if b.meta["tex_missing"]:
            b.note("tex_missing", b.meta["tex_missing"])
        return b.finish()


def main():
    src, dst = sys.argv[sys.argv.index("--") + 1:]
    mark("import")
    bpy.ops.wm.open_mainfile(filepath=src, load_ui=False, use_scripts=False)
    mark("open")
    d = Dump()
    m = d.run()
    if d.finder.timed_out:
        m.meta["no_cache"] = True                            # blend.convert() 가 캐시에 남기지 않는다
    mark("shape")
    print("CMV+ " + " ".join([*(f"{k} {v:.1f}" for k, v in d.sec.items()), *(f"{k} {m.meta[k]}" for k in ("objects", "tris"))]), flush=True)
    with open(dst, "wb") as f:
        wire.write(f, "model", m.meta, m.arr)
    mark("save")


main()
