"""합성 .blend 만들기: blender -b --factory-startup --python make_scenes.py -- 출력폴더 [이름...]"""
import os
import sys
import tempfile

import bpy
import numpy as np

out, *only = sys.argv[sys.argv.index("--") + 1:]


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def grid(name, n, k=0.0):
    """n x n 사각형, 물결 모양(UV 있음)"""
    y, x = np.mgrid[0:n + 1, 0:n + 1] / n
    co = np.stack([x, y, 0.2 * np.sin(x * 6 + k) * np.cos(y * 5 + k)], -1).reshape(-1, 3).astype(np.float32)
    i = (np.arange(n)[:, None] * (n + 1) + np.arange(n)).ravel()
    q = np.stack([i, i + 1, i + n + 2, i + n + 1], 1).ravel().astype(np.int32)
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(co)); me.vertices.foreach_set("co", co.ravel())
    me.loops.add(len(q)); me.loops.foreach_set("vertex_index", q)
    me.polygons.add(n * n); me.polygons.foreach_set("loop_start", np.arange(0, 4 * n * n, 4, dtype=np.int32))
    if bpy.app.version < (3, 6):
        me.polygons.foreach_set("loop_total", np.full(n * n, 4, np.int32))
    uv = me.uv_layers.new(name="UV")
    uv.data.foreach_set("uv", co[q][:, :2].ravel())
    me.update(calc_edges=True); me.validate()
    me.polygons.foreach_set("use_smooth", np.ones(n * n, bool))
    return me


def obj(me, at=(0, 0, 0), name=None, col=None):
    o = bpy.data.objects.new(name or me.name, me)
    o.location = at
    (col or bpy.context.scene.collection).objects.link(o)
    return o


def mat(name, c=(0.5, 0.1, 0.1, 1)):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Base Color"].default_value = c
    return m


def parts(count, n, levels, mirror=True, hide=None):
    ms = [mat(f"m{i}", (i / 10, 0.3, 0.5, 1)) for i in range(10)]
    for i in range(count):
        me = grid(f"part{i}", n, i)
        me.materials.append(ms[i % 10]); me.materials.append(ms[(i + 3) % 10])
        me.polygons.foreach_set("material_index", (np.arange(len(me.polygons)) % 5 == 0).astype(np.int32))
        o = obj(me, (i % 10 * 1.2, i // 10 * 1.2, 0))
        if mirror:
            o.modifiers.new("Mirror", "MIRROR").use_axis = (True, False, False)
        s = o.modifiers.new("Sub", "SUBSURF"); s.levels = levels; s.render_levels = levels
        if hide:
            hide(o)


def car():                 # 약 100만 삼각형
    parts(97, 12, 2, True)
    parts(97, 6, 2, False)


def car_heavy():           # 약 800만
    parts(100, 25, 3, True)


def instances():
    c = bpy.data.collections.new("bolt")
    bpy.context.scene.collection.children.link(c)
    b = obj(grid("bolt", 10), col=c); b.data.materials.append(mat("steel"))
    s = b.modifiers.new("Sub", "SUBSURF"); s.levels = 1
    for i in range(3000):
        e = bpy.data.objects.new(f"e{i}", None); e.instance_type = "COLLECTION"; e.instance_collection = c
        e.location = (i % 60, i // 60, 1); bpy.context.scene.collection.objects.link(e)
    me = grid("link", 8); me.materials.append(mat("rubber"))
    for i in range(3000):
        obj(me, (i % 60, i // 60, 3), f"l{i}")


def geonodes():
    """점 5000개에 나사 흩뿌리기"""
    src = obj(grid("screw", 8)); src.data.materials.append(mat("x"))
    pts = obj(grid("base", 70), (0, 0, 2)); pts.scale = (50, 50, 1)
    g = bpy.data.node_groups.new("gn", "GeometryNodeTree")
    if hasattr(g, "interface"):
        g.interface.new_socket("G", in_out="INPUT", socket_type="NodeSocketGeometry")
        g.interface.new_socket("G", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    else:
        g.inputs.new("NodeSocketGeometry", "G"); g.outputs.new("NodeSocketGeometry", "G")
    N = g.nodes.new
    a, z, i, oi = N("NodeGroupInput"), N("NodeGroupOutput"), N("GeometryNodeInstanceOnPoints"), N("GeometryNodeObjectInfo")
    oi.inputs["Object"].default_value = src
    g.links.new(a.outputs[0], i.inputs["Points"]); g.links.new(oi.outputs["Geometry"], i.inputs["Instance"]); g.links.new(i.outputs[0], z.inputs[0])
    pts.modifiers.new("gn", "NODES").node_group = g


def _tex(n, side, packed):
    r = np.random.default_rng(1)
    for i in range(n):
        im = bpy.data.images.new(f"t{i}", side, side)
        a = np.ones((side, side, 4), np.float32)
        a[..., :3] = np.repeat(np.repeat(r.random((side // 4, side // 4, 3), np.float32), 4, 0), 4, 1)
        im.pixels.foreach_set(a.ravel())
        im.filepath_raw = os.path.join(tempfile.gettempdir(), f"cmvt{i}.png"); im.file_format = "PNG"
        im.save()
        im.source = "FILE"
        if packed:
            im.pack()
        m = mat(f"tx{i}")
        t = m.node_tree.nodes.new("ShaderNodeTexImage"); t.image = im
        m.node_tree.links.new(t.outputs[0], next(x for x in m.node_tree.nodes if x.type == "BSDF_PRINCIPLED").inputs["Base Color"])
        me = grid(f"tp{i}", 40, i); me.materials.append(m); obj(me, (i, 0, 0))


def textures():
    _tex(12, 4096, True)


def hidden():
    """보이는 것은 car 의 일부, 숨긴 무거운 물체 60개(눈 끄기·화면 끄기·컬렉션 끄기)"""
    parts(20, 12, 2, True)
    col = bpy.data.collections.new("off"); bpy.context.scene.collection.children.link(col)
    for i in range(60):
        o = obj(grid(f"h{i}", 40, i), (i, 9, 0), col=col if i % 3 == 2 else None)
        s = o.modifiers.new("Sub", "SUBSURF"); s.levels = 4
        if i % 3 == 0:
            o.hide_viewport = True
        elif i % 3 == 1:
            o.hide_set(True)
    bpy.context.view_layer.layer_collection.children["off"].exclude = True


def shaders():
    """그림이 없는 복잡한 재질 40개: 섞기 노드가 앞 단계를 두 번씩 물려받는다"""
    for i in range(40):
        m = mat(f"s{i}"); nt = m.node_tree
        p = next(x for x in nt.nodes if x.type == "BSDF_PRINCIPLED")
        prev = nt.nodes.new("ShaderNodeTexNoise")
        for _k in range(8):
            x = nt.nodes.new("ShaderNodeMix" if bpy.app.version >= (3, 4) else "ShaderNodeMixRGB")
            if x.type == "MIX":
                x.data_type = "RGBA"
            for s in [s for s in x.inputs if s.enabled]:
                nt.links.new(prev.outputs[0], s)
            prev = x
            out_ = next(o for o in x.outputs if o.enabled)
            prev = type("P", (), {"outputs": [out_]})
        for k in ("Base Color", "Roughness", "Metallic"):
            nt.links.new(prev.outputs[0], p.inputs[k])
        me = grid(f"sp{i}", 20, i); me.materials.append(m); obj(me, (i, 0, 0))


def deadpath():
    """만든 사람 컴퓨터의 끊긴 네트워크 드라이브(Q:)를 가리키는 그림 20장"""
    for i in range(20):
        im = bpy.data.images.new(f"d{i}", 8, 8); im.source = "FILE"; im.filepath_raw = f"Q:/project/textures/d{i}.png"
        m = mat(f"dm{i}")
        t = m.node_tree.nodes.new("ShaderNodeTexImage"); t.image = im
        m.node_tree.links.new(t.outputs[0], next(x for x in m.node_tree.nodes if x.type == "BSDF_PRINCIPLED").inputs["Base Color"])
        me = grid(f"dp{i}", 20, i); me.materials.append(m); obj(me, (i, 0, 0))


def tiny():
    obj(grid("one", 4))


os.makedirs(out, exist_ok=True)
for f in (tiny, car, car_heavy, instances, geonodes, textures, hidden, shaders, deadpath):
    if only and f.__name__ not in only:
        continue
    reset()
    try:
        f()
    except Exception as e:
        print('SKIP', f.__name__, repr(e))
        continue
    p = os.path.join(out, f.__name__ + ".blend")
    bpy.ops.wm.save_as_mainfile(filepath=p, compress=False)
    print("MADE", f.__name__, os.path.getsize(p))
