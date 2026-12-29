"""3D 로더: 형식마다 작은 파일을 직접 만들어 읽고, 좌표·면·재질·알림·동작이 맞는지 본다. GL·창 없음."""
import base64
import gzip
import io
import json
import math
import ntpath
import os
import random
import re
import signal
import struct
import sys
import threading
import time
import types
import zipfile
import zlib

import numpy as np
import pytest
from PIL import Image

from oneview.model3d import blend, load_model, scene, textures, wire, worker
from oneview.model3d.camera import PRESETS, Orbit
from oneview.model3d.scene import GRAY, ModelError, TextureFinder, triangulate
from oneview.model3d.textures import decode
from oneview.model3d.worker import Loader


def png(color=(255, 0, 0), size=(4, 4), mode="RGB") -> bytes:
    b = io.BytesIO()
    Image.new(mode, size, color).save(b, "PNG")
    return b.getvalue()


def load(p, data=None):
    if data is not None:
        p.write_bytes(data if isinstance(data, bytes) else data.encode())
    return load_model(p)[0]


def verts(m):
    """그려지는 삼각형 (n, 3, 3)"""
    return m.arr["pos"][m.arr["idx"]].reshape(-1, 3, 3)


# ---------------- glTF ----------------
class Glb:
    """GLB 만들기: 배열을 넣으면 버퍼 보기와 접근자를 만들어 준다"""

    def __init__(self):
        self.bin, self.j = b"", {"asset": {"version": "2.0"}, "bufferViews": [], "accessors": [], "scene": 0, "scenes": [{"nodes": [0]}]}

    def raw(self, data: bytes, **kw) -> int:
        self.bin += b"\0" * (-len(self.bin) % 4)
        self.j["bufferViews"].append({"buffer": 0, "byteOffset": len(self.bin), "byteLength": len(data)} | kw)
        self.bin += data
        return len(self.j["bufferViews"]) - 1

    def acc(self, a, kind, **kw) -> int:
        a = np.asarray(a)
        ct = {"f4": 5126, "u2": 5123, "u1": 5121, "i2": 5122, "u4": 5125}[a.dtype.str[1:]]
        self.j["accessors"].append({"bufferView": self.raw(a.tobytes()), "componentType": ct, "count": len(a), "type": kind} | kw)
        return len(self.j["accessors"]) - 1

    def bytes(self) -> bytes:
        self.j["buffers"] = [{"byteLength": len(self.bin)}]
        js = json.dumps(self.j).encode()
        js += b" " * (-len(js) % 4)
        bn = self.bin + b"\0" * (-len(self.bin) % 4)
        return struct.pack("<4sII", b"glTF", 2, 28 + len(js) + len(bn)) + struct.pack("<I4s", len(js), b"JSON") + js + struct.pack("<I4s", len(bn), b"BIN\0") + bn


TRI = np.float32([[0, 0, 0], [1, 0, 0], [0, 1, 0]])


def tri_glb(node=None, attrs=None, **mat) -> Glb:
    g = Glb()
    prim = {"attributes": {"POSITION": g.acc(TRI, "VEC3")} | {k: g.acc(*v) for k, v in (attrs or {}).items()}, "indices": g.acc(np.uint16([0, 1, 2]), "SCALAR")}
    if mat:
        g.j["materials"] = [mat]
        prim["material"] = 0
    g.j |= {"meshes": [{"primitives": [prim]}], "nodes": [{"mesh": 0} | (node or {})]}
    return g


def test_glb_node_transform_and_info(tmp_path):
    g = tri_glb({"translation": [10, 0, 0], "scale": [2, 2, 2], "rotation": [0, 0, math.sin(math.pi / 4), math.cos(math.pi / 4)]})
    m = load(tmp_path / "a.glb", g.bytes())
    assert np.allclose(verts(m)[0], [[10, 0, 0], [10, 2, 0], [8, 0, 0]], atol=1e-5)
    assert (m.meta["tris"], m.meta["verts"], m.meta["objects"], m.meta["unit"]) == (1, 3, 1, "m")
    assert np.allclose(m.meta["bounds"], [[8, 0, 0], [10, 2, 0]], atol=1e-5)


def test_glb_mirrored_node_keeps_winding(tmp_path):
    """음수 크기: 면 방향이 뒤집히지 않아야 한쪽 면 재질이 사라지지 않는다"""
    def normal(p):
        t = verts(load(p))[0]
        return np.cross(t[1] - t[0], t[2] - t[0])
    (tmp_path / "a.glb").write_bytes(tri_glb().bytes())
    (tmp_path / "b.glb").write_bytes(tri_glb({"scale": [-1, 1, 1]}).bytes())
    assert normal(tmp_path / "a.glb")[2] > 0 and normal(tmp_path / "b.glb")[2] > 0


def test_glb_material_texture_and_blob(tmp_path):
    g = tri_glb(attrs={"TEXCOORD_0": (np.uint8([[0, 0], [255, 0], [0, 255]]), "VEC2")})
    g.j["accessors"][1]["normalized"] = True
    g.j["images"] = [{"bufferView": g.raw(png((0, 0, 255))), "mimeType": "image/png"}]
    g.j["textures"] = [{"source": 0}]
    g.j["materials"] = [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}, "metallicFactor": 0.25}, "alphaMode": "MASK", "doubleSided": True}]
    g.j["meshes"][0]["primitives"][0]["material"] = 0
    m = load(tmp_path / "한글 이름 (1).glb", g.bytes())
    mat = m.meta["materials"][0]
    assert mat["metal"] == 0.25 and mat["alpha"] == "mask" and mat["two_sided"] and mat["tex"]["base"][0] == 0
    assert np.allclose(m.arr["uv0"], [[0, 0], [1, 0], [0, 1]])
    assert m.meta["tex_embedded"] == 1
    w, h, strips = decode(m.meta["images"][0], m.arr, 4096)     # 파일 안 자리에서 바로 읽힌다
    assert (w, h, strips) == (4, 4, [bytes((0, 0, 255, 255)) * 16])
    assert decode(m.meta["images"][0], m.arr, 2)[:2] == (2, 2)


def test_texture_comes_in_strips(monkeypatch):
    """큰 텍스처는 화면이 끊기지 않게 가로 조각으로 나눠 준다: 조각은 한도 안이고 이으면 원래 그림"""
    im = Image.frombytes("RGBA", (5, 7), random.Random(3).randbytes(5 * 7 * 4))
    f = io.BytesIO()
    im.save(f, "PNG")
    monkeypatch.setattr(textures, "STRIP", 50)
    w, h, strips = decode({"blob": "a"}, {"a": np.frombuffer(f.getvalue(), np.uint8)}, 4096)
    assert (w, h, len(strips)) == (5, 7, 4) and all(len(s) % (4 * w) == 0 and len(s) <= 50 for s in strips)
    assert b"".join(strips) == im.tobytes()


def test_shrunk_texture_keeps_color_under_alpha():
    """알파에 광택 같은 다른 값을 넣은 텍스처: 줄일 때 알파를 곱해 색을 지우면 안 된다"""
    a = np.frombuffer(png((200, 100, 50, 0), (8, 8), "RGBA"), np.uint8)
    assert decode({"blob": "a"}, {"a": a}, 4)[2] == [bytes((200, 100, 50, 0)) * 16]


def test_glb_skin_and_animation(tmp_path):
    """관절이 1초 동안 위로 2 올라간다: 구운 행렬의 처음·끝이 맞는지"""
    g = tri_glb({"skin": 0}, {"JOINTS_0": (np.uint8([[0, 0, 0, 0]] * 3), "VEC4"), "WEIGHTS_0": (np.float32([[1, 0, 0, 0]] * 3), "VEC4")})
    g.j["nodes"] += [{"translation": [0, 1, 0]}]
    g.j["scenes"][0]["nodes"] = [0, 1]
    ibm = np.eye(4, dtype=np.float32)
    ibm[3, 1] = -1                                              # 열 우선: y 로 -1
    g.j["skins"] = [{"joints": [1], "inverseBindMatrices": g.acc(ibm.reshape(1, 16), "MAT4")}]
    t, v = g.acc(np.float32([0, 1]), "SCALAR"), g.acc(np.float32([[0, 1, 0], [0, 3, 0]]), "VEC3")
    g.j["animations"] = [{"name": "Idle_A", "samplers": [{"input": t, "output": v}], "channels": [{"sampler": 0, "target": {"node": 1, "path": "translation"}}]}]
    p = tmp_path / "s.glb"
    p.write_bytes(g.bytes())
    m, later = load_model(p)
    assert np.allclose(m.meta["bounds"], [[0, 0, 0], [1, 1, 0]], atol=1e-5)
    a = later()
    assert [(x["name"], x["duration"], x["frames"]) for x in a["anims"]] == [("Idle_A", 1.0, 31)]
    j = int(m.arr["jnt"][0, 0])
    pal = a["arr"]["pal0"][:, j]
    assert np.allclose(pal[0][:, 3], [0, 0, 0], atol=1e-5) and np.allclose(pal[15][:, 3], [0, 1, 0], atol=1e-5) and np.allclose(pal[-1][:, 3], [0, 2, 0], atol=1e-5)


def test_glb_static_skin_is_baked(tmp_path):
    g = tri_glb({"skin": 0}, {"JOINTS_0": (np.uint8([[0, 0, 0, 0]] * 3), "VEC4"), "WEIGHTS_0": (np.float32([[1, 0, 0, 0]] * 3), "VEC4")})
    g.j["nodes"] += [{"translation": [0, 5, 0]}]
    g.j["scenes"][0]["nodes"] = [0, 1]
    g.j["skins"] = [{"joints": [1]}]
    p = tmp_path / "s.glb"
    p.write_bytes(g.bytes())
    m, later = load_model(p)
    assert later is None and "jnt" not in m.arr and np.allclose(m.arr["pos"][:, 1], [5, 5, 6])


def test_glb_morph_animation(tmp_path):
    g = tri_glb()
    g.j["meshes"][0]["primitives"][0]["targets"] = [{"POSITION": g.acc(np.float32([[0, 0, 1]] * 3), "VEC3")}]
    t, w = g.acc(np.float32([0, 2]), "SCALAR"), g.acc(np.float32([0, 1]), "SCALAR")
    g.j["animations"] = [{"samplers": [{"input": t, "output": w}], "channels": [{"sampler": 0, "target": {"node": 0, "path": "weights"}}]}]
    p = tmp_path / "m.glb"
    p.write_bytes(g.bytes())
    m, later = load_model(p)
    a = later()
    assert m.meta["morphs"] == [{"first": 0, "count": 3, "targets": 1, "weights": [0.0], "normals": False}]
    assert np.allclose(a["arr"]["mw0"][[0, -1], 0], [0, 1]) and np.allclose(m.arr["morph0"][0], [[0, 0, 1]] * 3)


@pytest.mark.parametrize("change, code", [
    (lambda j: j["asset"].update(version="1.0"), "version"),
    (lambda j: j["accessors"][0].update(count=10 ** 6), "bad"),
    (lambda j: j["bufferViews"][0].update(extensions={"EXT_meshopt_compression": {}}), "compressed"),
    (lambda j: j["meshes"][0].update(primitives=[]), "ok"),
])
def test_glb_errors_have_codes(tmp_path, change, code):
    g = tri_glb()
    change(g.j)
    p = tmp_path / "a.glb"
    p.write_bytes(g.bytes())
    if code == "ok":                                            # 형태가 없으면 노드 자리를 점으로
        assert load_model(p)[0].meta["notes"][0][0] == "no_mesh"
        return
    with pytest.raises(ModelError) as e:
        load_model(p)
    assert e.value.code == code


def test_gltf_does_not_open_network_paths(tmp_path):
    g = tri_glb()
    g.j["buffers"] = [{"uri": "//server/share/x.bin", "byteLength": 4}]
    with pytest.raises(ModelError) as e:
        load(tmp_path / "a.gltf", json.dumps(g.j))
    assert e.value.code == "missing"


# ---------------- OBJ · FBX ----------------
OBJ = "{mtl}v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nvt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nusemtl m\nf 1/1 2/2 3/3 4/4\n"


def test_obj_quad_with_mtl_and_texture(tmp_path):
    (tmp_path / "Textures").mkdir()
    (tmp_path / "Textures" / "Color.PNG").write_bytes(png())
    (tmp_path / "a.mtl").write_text("newmtl m\nKd 0.5 0.25 1\nmap_Kd C:\\Users\\someone\\color.png\n")
    m = load(tmp_path / "a.obj", OBJ.format(mtl="mtllib a.mtl\n"))
    assert m.meta["tris"] == 2 and m.meta["verts"] == 4 and m.meta["notes"] == [] and m.meta["unit"] == ""
    assert len(m.arr["edge"]) == 8                              # 와이어프레임은 대각선 없이 사각형 테두리 4개
    assert "base" in m.meta["materials"][0]["tex"] and m.meta["images"][0]["src"][0].endswith("Color.PNG")
    assert m.meta["tex_embedded"] == 0 and np.allclose(m.arr["uv0"][:, 1].max(), 1)


def test_obj_says_why_it_is_gray(tmp_path):
    m = load(tmp_path / "a.obj", OBJ.format(mtl="mtllib gone.mtl\n"))
    assert m.meta["notes"] == [["no_mtl", 0]] and m.meta["materials"][0]["base"][:3] == pytest.approx(GRAY)     # 이름만 있는 재질도 흰색이 아니라 회색
    (tmp_path / "b.mtl").write_text("newmtl m\nmap_Kd gone.png\n")
    m = load(tmp_path / "b.obj", OBJ.format(mtl="mtllib b.mtl\n"))
    assert m.meta["notes"] == [["tex_missing", 1]]


@pytest.mark.parametrize("enc", ["utf-8", "cp949"])
def test_obj_with_korean_names(tmp_path, enc):
    """옛 윈도우 프로그램은 CP949 로 저장한다: 길이가 같은 한글 재질 이름이 섞이지 않고, 한글 이름의 MTL·그림도 찾는다"""
    (tmp_path / "빨강.png").write_bytes(png())
    (tmp_path / "장면 재질.mtl").write_bytes("newmtl 재질\nmap_Kd 빨강.png\nnewmtl 나무\nKd 0 1 0\n".encode(enc))
    m = load(tmp_path / "장면.obj", ("mtllib 장면 재질.mtl\nv 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nvt 0 0\n"
                                   "usemtl 재질\nf 1/1 2/1 3/1\nusemtl 나무\nf 1/1 3/1 4/1\n").encode(enc))
    mats = {x["name"]: x for x in m.meta["materials"]}
    assert set(mats) == {"재질", "나무"} and m.meta["notes"] == []
    assert "base" in mats["재질"]["tex"] and mats["나무"]["base"][:3] == pytest.approx([0, 1, 0])


def test_obj_same_file_for_color_and_alpha(tmp_path):
    """map_d 가 색 그림과 같은 파일이면 그 알파를 쓴다(빨강 채널로 잘못 읽으면 안 보이게 된다)"""
    (tmp_path / "t.png").write_bytes(png((0, 0, 0, 255), mode="RGBA"))
    (tmp_path / "a.mtl").write_text("newmtl m\nmap_Kd t.png\nmap_d t.png\n")
    m = load(tmp_path / "a.obj", OBJ.format(mtl="mtllib a.mtl\n"))
    assert set(m.meta["materials"][0]["tex"]) == {"base"} and len(m.meta["images"]) == 1 and m.meta["materials"][0]["alpha"] == "blend"


FBX = """; FBX 7.4.0 project file
FBXHeaderExtension:  {{
	FBXVersion: 7400
}}
GlobalSettings:  {{
	Properties70:  {{
		P: "UpAxis", "int", "Integer", "",2
		P: "UpAxisSign", "int", "Integer", "",1
		P: "FrontAxis", "int", "Integer", "",1
		P: "FrontAxisSign", "int", "Integer", "",-1
		P: "CoordAxis", "int", "Integer", "",0
		P: "CoordAxisSign", "int", "Integer", "",1
		P: "UnitScaleFactor", "double", "Number", "",{unit}
	}}
}}
Objects:  {{
	Geometry: 1, "Geometry::g", "Mesh" {{
		Vertices: *12 {{
			a: 0,0,0,2,0,0,2,0,3,0,0,3
		}}
		PolygonVertexIndex: *4 {{
			a: 0,1,2,-4
		}}
	}}
	Model: 2, "Model::plane", "Mesh" {{
	}}
}}
Connections:  {{
	C: "OO",1,2
	C: "OO",2,0
}}
"""


@pytest.mark.parametrize("unit, name", [(1, "cm"), (100, "m"), (2.54, "in")])
def test_fbx_axes_and_unit(tmp_path, unit, name):
    """Z 가 위인 FBX: 높이 3 이 Y 로 서고, 단위는 파일에 적힌 그대로"""
    m = load(tmp_path / "a.fbx", FBX.format(unit=unit))
    size = np.subtract(*reversed(m.meta["bounds"]))
    assert np.allclose(size, [2, 3, 0], atol=1e-5) and m.meta["unit"] == name
    assert (m.meta["tris"], m.meta["objects"], len(m.arr["edge"])) == (2, 1, 8)


# ---------------- STL · PLY · 3MF · VOX · DAE · USD ----------------
def stl(head=b"solid tricky name") -> bytes:
    return head.ljust(80, b" ") + struct.pack("<I", 1) + struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 0, 2, 0)


def test_stl_binary_even_if_it_says_solid(tmp_path):
    m = load(tmp_path / "a.stl", stl())
    assert m.meta["tris"] == 1 and np.allclose(np.subtract(*reversed(m.meta["bounds"])), [1, 2, 0]) and m.meta["notes"] == [["no_color", 0]]


def test_stl_ascii(tmp_path):
    f = "facet normal 0 0 1\n outer loop\n  vertex 0 0 0\n  vertex 1.5e0 0 0\n  vertex 0 0 2\n endloop\nendfacet\n"
    m = load(tmp_path / "a.stl", "solid x\n" + f * 2 + "endsolid x\n")
    assert m.meta["tris"] == 2 and np.allclose(m.meta["bounds"][1], [1.5, 2, 0])


def test_ply_ascii_color_and_mixed_faces(tmp_path):
    t = ("ply\nformat ascii 1.0\nelement vertex 5\nproperty float x\nproperty float y\nproperty float z\nproperty uchar red\nproperty uchar green\n"
         "property uchar blue\nelement face 2\nproperty list uchar int vertex_indices\nend_header\n"
         "0 0 0 255 0 0\n1 0 0 255 0 0\n1 0 1 255 0 0\n0 0 1 255 0 0\n2 0 0 255 0 0\n4 0 1 2 3\n3 1 4 2\n")
    m = load(tmp_path / "a.ply", t)
    assert m.meta["tris"] == 3 and m.meta["notes"] == [] and tuple(m.arr["col"][0]) == (65535, 0, 0, 65535)
    assert len(m.arr["edge"]) == 14


def test_ply_binary_points_and_faces(tmp_path):
    head = "ply\nformat binary_little_endian 1.0\nelement vertex 3\nproperty float x\nproperty float y\nproperty float z\n{f}end_header\n"
    v = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 0, 1)
    m = load(tmp_path / "p.ply", head.format(f="").encode() + v)
    assert m.meta["parts"][0][3] == 2 and m.meta["tris"] == 0                                    # 점 구름
    f = "element face 2\nproperty list uchar uint vertex_indices\n"
    m = load(tmp_path / "f.ply", head.format(f=f).encode() + v + struct.pack("<B3IB3I", 3, 0, 1, 2, 3, 0, 2, 1))
    assert m.meta["tris"] == 2


def three_mf(tmp_path, body, name="a.3mf", extra=None):
    ns = 'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06"'
    p = tmp_path / name
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("3D/3dmodel.model", f'<?xml version="1.0"?><model unit="millimeter" {ns}>{body}</model>')
        for k, v in (extra or {}).items():
            z.writestr(k, f'<?xml version="1.0"?><model {ns}>{v}</model>')
    return p


MESH3MF = ('<object id="{id}"{at}><mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/><vertex x="0" y="0" z="20"/></vertices>'
           '<triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object>')


def test_3mf_components_transform_and_color(tmp_path):
    body = ('<resources><basematerials id="5"><base name="r" displaycolor="#FF0000FF"/></basematerials>' + MESH3MF.format(id=1, at=' pid="5" pindex="0"')
            + '<object id="2"><components><component objectid="1" transform="1 0 0 0 1 0 0 0 1 5 0 0"/><component objectid="1"/></components></object></resources>'
            '<build><item objectid="2"/></build>')
    m = load_model(three_mf(tmp_path, body))[0]
    assert m.meta["objects"] == 2 and m.meta["unit"] == "mm" and np.allclose(m.meta["bounds"], [[0, 0, 0], [15, 20, 0]])
    assert tuple(m.arr["col"][0]) == (65535, 0, 0, 65535) and m.meta["notes"] == []


def test_3mf_parts_in_other_files(tmp_path):
    """슬라이서(Bambu 등)가 쓰는 방식: 물체가 다른 .model 파일에 들어 있다"""
    body = '<resources><object id="2"><components><component p:path="/3D/Objects/o.model" objectid="1"/></components></object></resources><build><item objectid="2"/></build>'
    m = load_model(three_mf(tmp_path, body, extra={"3D/Objects/o.model": f"<resources>{MESH3MF.format(id=1, at='')}</resources><build/>"}))[0]
    assert m.meta["tris"] == 1 and m.meta["notes"] == [["no_color", 0]]


def test_vox_hides_inner_faces(tmp_path):
    def chunk(i, d):
        return i + struct.pack("<ii", len(d), 0) + d
    pal = bytearray(1024)
    pal[4:8] = bytes((0, 255, 0, 255))                          # 색 번호 2 -> 표의 1번 자리
    body = chunk(b"SIZE", struct.pack("<iii", 2, 1, 1)) + chunk(b"XYZI", struct.pack("<i", 2) + bytes((0, 0, 0, 2, 1, 0, 0, 2))) + chunk(b"RGBA", bytes(pal))
    m = load(tmp_path / "a.vox", b"VOX " + struct.pack("<i", 150) + b"MAIN" + struct.pack("<ii", 0, len(body)) + body)
    assert m.meta["tris"] == 20 and m.meta["verts"] == 2 and tuple(m.arr["col"][0][:3]) == (0, 65535, 0)      # 상자 둘 = 겉면 10개
    t = verts(m)
    n, mid = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), t.mean(1) - t.reshape(-1, 3).mean(0)
    assert ((n * mid).sum(1) > 0).all()                         # 면이 모두 바깥을 본다


DAE = """<?xml version="1.0"?><COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">
<asset><unit name="centimeter" meter="0.01"/><up_axis>Z_UP</up_axis></asset>
<library_effects><effect id="e"><profile_COMMON><technique sid="c"><lambert><diffuse><color>0 1 0 1</color></diffuse></lambert></technique></profile_COMMON></effect></library_effects>
<library_materials><material id="m"><instance_effect url="#e"/></material></library_materials>
<library_geometries><geometry id="g"><mesh><source id="p"><float_array id="pa" count="12">0 0 0 2 0 0 2 0 3 0 0 3</float_array>
<technique_common><accessor source="#pa" count="4" stride="3"/></technique_common></source><vertices id="v"><input semantic="POSITION" source="#p"/></vertices>
<polylist count="1" material="s"><input semantic="VERTEX" source="#v" offset="0"/><vcount>4</vcount><p>0 1 2 3</p></polylist></mesh></geometry></library_geometries>
<library_visual_scenes><visual_scene id="vs"><node><translate>1 0 0</translate><instance_geometry url="#g"><bind_material><technique_common>
<instance_material symbol="s" target="#m"/></technique_common></bind_material></instance_geometry></node></visual_scene></library_visual_scenes>
<scene><instance_visual_scene url="#vs"/></scene></COLLADA>"""


def test_dae(tmp_path):
    m = load(tmp_path / "a.dae", DAE)
    assert np.allclose(m.meta["bounds"], [[1, 0, 0], [3, 3, 0]]) and m.meta["unit"] == "cm" and m.meta["tris"] == 2
    assert m.meta["materials"][0]["base"][:3] == [0, 1, 0]


def test_usda(tmp_path):
    m = load(tmp_path / "a.usda", '#usda 1.0\n(\n upAxis = "Z"\n metersPerUnit = 0.01\n)\ndef Mesh "q" {\n int[] faceVertexCounts = [4]\n int[] faceVertexIndices = [0,1,2,3]\n'
             ' point3f[] points = [(0,0,0),(2,0,0),(2,0,3),(0,0,3)]\n double3 xformOp:translate = (1,0,0)\n uniform token[] xformOpOrder = ["xformOp:translate"]\n}\n')
    assert np.allclose(m.meta["bounds"], [[1, 0, 0], [3, 3, 0]]) and m.meta["unit"] == "cm" and m.meta["tris"] == 2


# 물체 「세모」, 재질 「재질」, 그림 「textures/빨강.png」 하나씩. Blender 5.0 이 기본 설정으로 내보낸 그대로(zlib + base64)
KOREAN_USDZ = """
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
xwudcTawaOY52z1f8DinlCjA=="""


def test_usd_with_korean_names(tmp_path):
    """이름에 한글이 들어도 열리고 재질 이름과 그림을 찾는다(tinyusdz 는 이런 파일을 거부하고, USDZ 는 이름이 UTF-8 이라는 표시가 없다)"""
    m = load(tmp_path / "a.usdz", zlib.decompress(base64.b64decode(KOREAN_USDZ)))
    assert m.meta["tris"] == 1 and m.meta["notes"] == [] and [x["name"] for x in m.meta["materials"]] == ["재질"]
    assert decode(m.meta["images"][0], m.arr, 64)[2] == [bytes((255, 0, 0, 255)) * 4] and m.meta["tex_embedded"] == 1
    with zipfile.ZipFile(tmp_path / "a.usdz") as z:
        z.extract("tri.usdc", tmp_path)
    (tmp_path / "textures").mkdir()
    (tmp_path / "textures" / "빨강.png").write_bytes(png())
    m = load(tmp_path / "tri.usdc")
    assert m.meta["tris"] == 1 and m.meta["notes"] == [] and "src" in m.meta["images"][0]
    m = load(tmp_path / "b.usda", '#usda 1.0\ndef Mesh "세모" {\n int[] faceVertexCounts = [3]\n int[] faceVertexIndices = [0,1,2]\n'
             ' point3f[] points = [(0,0,0),(2,0,0),(2,3,0)]\n}\n')
    assert m.meta["tris"] == 1


# ---------------- BLEND ----------------
def blend_bytes(new=False, preview=True) -> bytes:
    px = bytes((255, 0, 0, 255)) * 2 + bytes((0, 0, 255, 255)) * 2          # 아래 줄 빨강, 위 줄 파랑
    test = struct.pack("<ii", 2, 2) + px

    def block(code, d):
        return (struct.pack("<4siqqq", code, 0, 0, len(d), 1) if new else struct.pack("<4siqii", code, len(d), 0, 0, 1)) + d
    return (b"BLENDER17-01v0500" if new else b"BLENDER-v306") + block(b"REND", b"\0" * 8) + (block(b"TEST", test) if preview else b"") + block(b"GLOB", b"\0" * 64)


@pytest.mark.parametrize("pack", ["plain", "gzip", "zstd"])
@pytest.mark.parametrize("new", [False, True])
def test_blend_preview(tmp_path, pack, new):
    from compression import zstd
    d = {"plain": lambda b: b, "gzip": gzip.compress, "zstd": zstd.compress}[pack](blend_bytes(new))
    m = load(tmp_path / "a.blend", d)
    assert m.meta["preview_only"] and m.meta["app"] == ("Blender 5.0" if new else "Blender 3.6")
    assert m.arr["preview"].tolist() == [[[0, 0, 255, 255]] * 2, [[255, 0, 0, 255]] * 2]        # 위에서 아래로


def test_blend_without_preview_or_broken(tmp_path):
    assert "preview" not in load(tmp_path / "a.blend", blend_bytes(True, preview=False)).arr
    for bad in (b"hello", blend_bytes()[:20], b"\x28\xb5\x2f\xfd" + b"junk" * 8):
        try:
            assert "preview" not in load(tmp_path / "b.blend", bad).arr
        except ModelError as e:
            assert e.code == "bad"


def test_blender_never_runs_scripts_in_the_file(tmp_path):
    c = blend.command("blender", (5, 0), tmp_path / "a.blend", tmp_path / "o")
    assert c.index("--factory-startup") < c.index("--python") and "--disable-autoexec" in c and "--offline-mode" in c and "--background" in c
    assert c[c.index("--") + 1:] == [str(tmp_path / "a.blend"), str(tmp_path / "o")]            # 파일은 우리 스크립트의 인자로만
    assert "--offline-mode" not in blend.command("blender", (3, 6), tmp_path / "a", tmp_path / "b")
    assert "use_scripts=False" in (blend.Path(blend.__file__).with_name("blender_dump.py")).read_text(encoding="utf-8")


def fake_blender(monkeypatch, code: str):
    """Blender 대신 파이썬 조각을 돌린다(sys.argv[1] = 결과 파일)"""
    monkeypatch.setattr(blend, "find_blender", lambda: ("x", (5, 0)))
    monkeypatch.setattr(blend, "command", lambda exe, ver, src, dst: [sys.executable, "-c", f"import sys, time\ndef mark(s): print('CMV', s, time.time(), flush=True)\n{code}", str(dst)])


def test_blend_convert_reports_stage_times(tmp_path, monkeypatch):
    m = load(tmp_path / "a.obj", "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
    with (tmp_path / "good").open("wb") as f:
        wire.write(f, "model", m.meta, m.arr)
    fake_blender(monkeypatch, f"mark('start'); print('Info: other'); time.sleep(0.3); mark('open'); print('CMV+ mesh 0.1 tris 1')\n"
                              f"open(sys.argv[1], 'wb').write(open({str(tmp_path / 'good')!r}, 'rb').read()); mark('save')")
    dst = tmp_path / "c" / "k.1.cmv3d"
    got = blend.convert(tmp_path / "a.blend", dst).meta["stages"]
    assert re.fullmatch(r"blender 5\.0 start [\d.]+ open 0\.[3-9] save [\d.]+ exit [\d.]+ \(mesh 0\.1 tris 1\)", got), got
    assert [p.name for p in dst.parent.iterdir()] == [dst.name]                   # 남는 임시 파일 없음
    assert "stages" not in blend.convert(tmp_path / "a.blend", dst).meta          # 캐시에서 읽은 것


def test_blend_result_with_skipped_drive_is_not_cached(tmp_path, monkeypatch):
    """답 없는 드라이브의 그림을 건너뛴 결과는 보여 주기만 한다. 다시 열면 새로 변환하고, 그때 다 찾았으면 캐시에 남는다."""
    m = load(tmp_path / "a.ply", b"ply\nformat ascii 1.0\nelement vertex 3\nproperty float x\nproperty float y\nproperty float z\nelement face 1\n"
                                 b"property list uchar int vertex_indices\nend_header\n0 0 0\n1 0 0\n0 1 0\n3 0 1 2\n")
    dst = tmp_path / "c" / "k.1.cmv3d"
    for skipped in (True, False):
        with (tmp_path / "out").open("wb") as f:
            wire.write(f, "model", m.meta | ({"no_cache": True} if skipped else {"tex_missing": 1}), m.arr)
        fake_blender(monkeypatch, f"open(sys.argv[1], 'wb').write(open({str(tmp_path / 'out')!r}, 'rb').read())")
        got = blend.convert(tmp_path / "a.blend", dst)
        assert got.meta["tris"] == 1 and "stages" in got.meta
        assert [p.name for p in dst.parent.iterdir()] == ([] if skipped else [dst.name])


@pytest.mark.parametrize("timed_out", [True, False])
def test_blend_dump_marks_result_when_drive_timed_out(tmp_path, monkeypatch, timed_out):
    ops = types.SimpleNamespace(wm=types.SimpleNamespace(open_mainfile=lambda **k: None))
    path = blend.Path(blend.__file__).with_name("blender_dump.py")
    for k, v in {"bpy": types.SimpleNamespace(ops=ops), "scene": scene, "wire": wire}.items():
        monkeypatch.setitem(sys.modules, k, v)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "argv", ["blender", "--", "a.blend", str(tmp_path / "o")])
    g = {"__file__": str(path), "__name__": "dump"}
    exec(compile(path.read_text(encoding="utf-8").removesuffix("main()\n"), str(path), "exec"), g)
    meta = {"objects": 0, "tris": 0}
    g["Dump"] = lambda: types.SimpleNamespace(finder=types.SimpleNamespace(timed_out=timed_out), sec={}, run=lambda: scene.Model(meta))
    g["main"]()
    with (tmp_path / "o").open("rb") as f:
        assert wire.read(f)[1].get("no_cache", False) == timed_out


def test_blend_convert_timeout_and_failure_tell_why(tmp_path, monkeypatch):
    dst = tmp_path / "c" / "k.1.cmv3d"
    fake_blender(monkeypatch, "mark('start'); mark('open'); time.sleep(30)")
    with pytest.raises(ModelError) as e:
        blend.convert(tmp_path / "a.blend", dst, timeout=1.5)
    assert e.value.code == "blender_timeout" and re.search(r"start [\d.]+ open [\d.]+ stuck [\d.]+$", e.value.detail), e.value.detail
    fake_blender(monkeypatch, "mark('start'); sys.exit(7)")
    with pytest.raises(ModelError) as e:
        blend.convert(tmp_path / "a.blend", dst)
    assert e.value.code == "blender_failed" and e.value.detail.startswith("code 7 ") and not list(dst.parent.iterdir())


def test_blend_image_search_is_not_exponential(monkeypatch, capsys):
    """갈라졌다 모이는 노드 8단(3갈래): 예전에는 재질 하나에 3^8 = 6561 갈래를 다 돌았다"""
    class Node:
        type, count = "MIX", 0

        def __init__(self, name, prev=(), image=None):
            self.name, self.image = name, image
            if image:
                self.type = "TEX_IMAGE"
            self._in = [NS(is_linked=True, links=[NS(from_node=p)]) for p in prev]

        @property
        def inputs(self):
            Node.count += 1
            return self._in

    NS = types.SimpleNamespace
    path = blend.Path(blend.__file__).with_name("blender_dump.py")
    monkeypatch.setitem(sys.modules, "bpy", NS())
    monkeypatch.setitem(sys.modules, "scene", scene)
    monkeypatch.setitem(sys.modules, "wire", wire)
    monkeypatch.setattr(sys, "path", list(sys.path))
    g = {"__file__": str(path), "__name__": "dump"}
    exec(compile(path.read_text(encoding="utf-8").removesuffix("main()\n"), str(path), "exec"), g)
    n = Node("noise")
    for i in range(8):
        n = Node(f"mix{i}", [n] * 3)
    assert g["image_of"](NS(links=[NS(from_node=n)])) is None and Node.count < 20
    n = Node("noise")
    for i in range(4):
        n = Node(f"mix{i}", [n, n, Node("t", image=f"그림{i}")])
    assert g["image_of"](NS(links=[NS(from_node=n)])) == "그림0"                      # 찾는 순서는 그대로(먼저 이어진 쪽의 가장 안쪽)


# ---------------- 공통 ----------------
def area(p, t):
    return np.linalg.norm(np.cross(p[t[:, 1]] - p[t[:, 0]], p[t[:, 2]] - p[t[:, 0]]), axis=1).sum() / 2


@pytest.mark.parametrize("poly, want", [
    ([(0, 0), (4, 0), (1, 1), (0, 4)], 4.0),                                                    # 오목 사각형
    ([(0, 0), (4, 0), (4, 4), (2, 1), (0, 4)], 10.0),                                           # 오목 오각형
    ([(0, 0), (6, 0), (6, 6), (4, 6), (4, 2), (2, 2), (2, 6), (0, 6)], 28.0),                   # ㄷ자
])
def test_triangulate_concave(poly, want):
    """부채꼴로 나누면 넓이가 커진다(면이 바깥으로 삐져나온다)"""
    p = np.array([(x, y, 0) for x, y in poly], float)
    for q in (p, p[::-1], p[:, [2, 0, 1]]):
        t, own = triangulate(np.array([0]), np.array([len(q)]), q)
        assert len(t) == len(q) - 2 and abs(area(q, t) - want) < 1e-9 and (own == 0).all()


def test_texture_finder(tmp_path):
    (tmp_path / "Maps").mkdir()
    (tmp_path / "Maps" / "Skin.png").write_bytes(b"x")
    f = TextureFinder(tmp_path / "a.fbx")
    assert f.find("D:\\work\\skin.PNG").endswith("Skin.png")
    assert f.find("x/skin.tga").endswith("Skin.png")            # 확장자만 바뀐 그림
    assert f.find("nothing.png") is None


def test_texture_finder_never_touches_network(tmp_path, monkeypatch):
    seen = []
    real = type(tmp_path).is_file
    monkeypatch.setattr(type(tmp_path), "is_file", lambda self: seen.append(str(self)) or real(self))
    assert TextureFinder(tmp_path / "a.fbx").find("\\\\evil\\share\\t.png", "//evil/t.png", "http://evil/t.png") is None
    assert not [s for s in seen if "evil" in s]


@pytest.mark.parametrize("kind, wait", [(4, False), (3, True)])
def test_texture_finder_skips_dead_network_drive(tmp_path, monkeypatch, kind, wait):
    """답이 없는 네트워크 드라이브는 한 번만 짧게 기다린다. 이 컴퓨터의 디스크(잠들었다 깨어남)는 끝까지 기다린다."""
    asked, real = [], os.path.exists
    monkeypatch.setattr(os.path, "splitdrive", ntpath.splitdrive)
    monkeypatch.setattr(os.path, "exists", lambda p: (asked.append(p), time.sleep(0.6))[0] if str(p).startswith("Q:") else real(p))
    monkeypatch.setattr(scene, "_drive_type", lambda d: kind, raising=True)
    monkeypatch.setattr(scene, "DRIVE_WAIT", 0.1)
    (tmp_path / "b.png").write_bytes(b"x")
    f, t = TextureFinder(tmp_path / "a.blend"), time.time()
    assert [f.find(f"Q:/work/{n}.png") for n in "abc"] == [None, str(tmp_path / "b.png"), None]      # 이름으로 찾기는 그대로
    assert asked == ["Q:/"] and (time.time() - t > 0.5) == wait
    assert f.timed_out != wait                                   # 답은 했는데 파일이 없는 것은 시간 초과가 아니다


def test_damaged_files_only_raise_model_errors(tmp_path):
    """무작위로 망가뜨린 파일: 죽지 않고, 알려진 오류(또는 그럭저럭 읽힘)만 나온다"""
    src = {"a.glb": tri_glb().bytes(), "a.obj": OBJ.format(mtl="").encode(), "a.fbx": FBX.format(unit=1).encode(), "a.stl": stl(), "a.dae": DAE.encode(),
           "a.blend": blend_bytes(True), "a.3mf": three_mf(tmp_path, f"<resources>{MESH3MF.format(id=1, at='')}</resources><build><item objectid='1'/></build>").read_bytes(),
           "a.ply": b"ply\nformat ascii 1.0\nelement vertex 3\nproperty float x\nproperty float y\nproperty float z\nelement face 1\nproperty list uchar int vertex_indices\n"
                    b"end_header\n0 0 0\n1 0 0\n0 1 0\n3 0 1 2\n"}
    r, bad = random.Random(7), []
    for name, data in src.items():
        for _ in range(60):
            b = bytearray(data)
            if r.random() < 0.3:
                b = b[:r.randrange(len(b))]
            for _k in range(r.choice((1, 3, 10))):
                if b:
                    b[r.randrange(len(b))] = r.randrange(256)
            p = tmp_path / f"d_{name}"
            p.write_bytes(bytes(b))
            try:
                m, later = load_model(p)
                if later:
                    later()
            except ModelError:
                pass
            except Exception as e:  # noqa: BLE001
                bad.append((name, type(e).__name__, str(e)[:80]))
    assert not bad, bad[:5]


# ---------------- 읽기 프로세스 ----------------
class Box:
    def __init__(self):
        self.got, self.ev = [], threading.Event()
        self.ld = Loader(self.put)

    def put(self, rid, kind, meta, arr):
        self.got.append((rid, kind, meta, arr))
        self.ev.set()

    def wait(self, rid, kinds, sec=20):
        end = time.time() + sec
        while time.time() < end:
            hit = next((g for g in self.got if g[0] == rid and g[1] in kinds), None)
            if hit:
                return hit
            self.ev.wait(0.05)
            self.ev.clear()
        raise AssertionError(f"{kinds} 가 오지 않음: {[g[:2] for g in self.got]}")


@pytest.fixture
def box():
    b = Box()
    yield b
    b.ld.close()


def test_worker_loads_and_reports_errors(tmp_path, box):
    (tmp_path / "가 나.glb").write_bytes(tri_glb().bytes())
    (tmp_path / "bad.glb").write_bytes(b"glTF" + b"\0" * 40)
    r = box.ld.request(tmp_path / "가 나.glb")
    _r, _k, meta, arr = box.wait(r, ("model",))
    assert meta["tris"] == 1 and np.allclose(arr["pos"], TRI)
    box.wait(r, ("done",))
    pid = box.ld._p.pid
    r = box.ld.request(tmp_path / "bad.glb")
    assert box.wait(r, ("error",))[2]["code"] in ("bad", "version")
    box.wait(r, ("done",))                                      # 끝나기 전에 다음 것을 보내면 일부러 새 프로세스로 바꾼다
    assert box.wait(box.ld.request(tmp_path / "none.glb"), ("error",))[2]["code"] == "missing"
    assert box.ld._p.pid == pid                                 # 오류가 나도 같은 프로세스를 계속 쓴다


@pytest.mark.skipif(os.name == "nt", reason="신호로 멈춰 세우는 시험")
def test_worker_crash_and_replacement(tmp_path, box):
    """읽다가 죽으면 오류로 알리고, 다음 파일은 새 프로세스로 열린다. 멈춘 일은 새 요청이 밀어낸다."""
    p = tmp_path / "a.glb"
    p.write_bytes(tri_glb().bytes())
    box.wait(box.ld.request(p), ("done",))
    os.kill(box.ld._p.pid, signal.SIGSTOP)                       # 멈춘 척: 요청을 받아도 답하지 않는다
    r = box.ld.request(p)
    os.kill(box.ld._p.pid, signal.SIGKILL)
    assert box.wait(r, ("error",))[2]["code"] == "crash"
    box.wait(box.ld.request(p), ("done",))
    os.kill(box.ld._p.pid, signal.SIGSTOP)
    stuck, nxt = box.ld.request(p), box.ld.request(p)
    box.wait(nxt, ("model",))
    assert not [g for g in box.got if g[0] == stuck]


def test_worker_retires_after_a_big_file(tmp_path, box):
    """큰 파일을 읽은 프로세스는 물러나고(쥔 메모리를 돌려준다), 바로 이어진 요청도 거짓 오류 없이 열린다"""
    big = tmp_path / "big.stl"
    n = worker.HEAVY // 50 + 10
    big.write_bytes(b"\0" * 80 + struct.pack("<I", n) + bytes(50 * n))
    p = tmp_path / "a.glb"
    p.write_bytes(tri_glb().bytes())
    r = box.ld.request(big)
    pid = box.ld._p.pid
    box.wait(r, ("done",))
    k = box.ld.request(p)
    box.wait(k, ("done",))
    assert box.ld._p.pid != pid and [g[1] for g in box.got if g[0] == k] == ["model", "done"]


@pytest.mark.skipif(os.name == "nt", reason="신호로 멈춰 세우는 시험")
def test_next_worker_waits_while_a_big_file_is_read(tmp_path, box):
    """큰 파일을 읽는 동안 다음 프로세스를 미리 띄워 둔다: 도중에 다른 파일로 넘어가도 시작 시간을 기다리지 않는다"""
    big, p = tmp_path / "big.stl", tmp_path / "a.glb"
    big.write_bytes(b"\0" * (worker.HEAVY + 1))
    p.write_bytes(tri_glb().bytes())
    box.wait(box.ld.request(p), ("done",))
    assert box.ld._next is None                                  # 작은 파일에는 하나면 된다
    os.kill(box.ld._p.pid, signal.SIGSTOP)
    box.ld.request(big)
    end = time.time() + 10
    while box.ld._next is None and time.time() < end:
        time.sleep(0.01)
    spare = box.ld._next
    box.wait(box.ld.request(p), ("done",))
    assert box.ld._p is spare and box.ld._next is None
    box.ld.request(big)
    while box.ld._next is None and box.ld._busy and time.time() < end:
        time.sleep(0.005)
    ps = [q for q in (box.ld._p, box.ld._next) if q is not None]
    box.ld.close()
    assert ps and all(q.wait(10) is not None for q in ps)        # 닫으면 둘 다 끝난다


# ---------------- 카메라 ----------------
@pytest.mark.parametrize("name, axis", [("front", (0, 0, 1)), ("back", (0, 0, -1)), ("left", (-1, 0, 0)), ("right", (1, 0, 0)), ("top", (0, 1, 0)), ("bottom", (0, -1, 0))])
def test_camera_presets(name, axis):
    c = Orbit()
    c.set_preset(name)
    assert np.allclose(c.basis()[2], axis, atol=1e-9) and c.preset() == name       # 카메라는 그 축 쪽에서 본다
    c.rotate(5, 0)
    assert c.preset() is None


def project(c, p, w, h):
    q = c.proj(w / h) @ c.view() @ np.array([*p, 1])
    return (q[0] / q[3] + 1) / 2 * w, (1 - q[1] / q[3]) / 2 * h


@pytest.mark.parametrize("name", PRESETS)
def test_camera_fit_shows_everything(name):
    c = Orbit()
    c.set_bounds((-1, 0, -4), (1, 6, 2))
    c.set_preset(name)
    for w, h in ((1200, 600), (400, 900)):
        c.fit(w / h)
        xy = np.array([project(c, (x, y, z), w, h) for x in (-1, 1) for y in (0, 6) for z in (-4, 2)])
        assert (xy >= 0).all() and (xy <= (w, h)).all()
        assert max(np.ptp(xy[:, 0]) / w, np.ptp(xy[:, 1]) / h) > 0.6                             # 너무 작지도 않다


def test_camera_zoom_keeps_point_under_cursor():
    c = Orbit()
    p = c.plane_point(700, 150, 1000, 600)
    d = c.dist
    c.zoom(1.5, 700, 150, 1000, 600)
    assert np.allclose(project(c, p, 1000, 600), (700, 150), atol=1e-6) and abs(c.dist - d / 1.5) < 1e-9
