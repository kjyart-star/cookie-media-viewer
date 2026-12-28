"""USDZ·USD 읽기(tinyusdz). 처음 자세만 보여 준다(뼈대·시간 샘플 애니메이션은 아직 하지 않음)."""
from __future__ import annotations

import re
import struct
import unicodedata
import zipfile
from pathlib import Path

import numpy as np

from .scene import Z_UP, Builder, ModelError, TextureFinder, face_edges, linear_colors, triangulate

_WRAP = {"repeat": 0, "clamp_to_edge": 1, "clamp_to_border": 1, "mirror": 2}
_UNITS = {1.0: "m", 0.01: "cm", 0.001: "mm", 0.0254: "in", 0.3048: "ft"}


def _zip_members(path: Path) -> dict[str, tuple[int, int]]:
    """USDZ 안 파일의 자리: 이름 -> (시작, 길이). 규격상 압축하지 않으므로 원본 파일에서 바로 읽을 수 있다."""
    out = {}
    with zipfile.ZipFile(path) as z, path.open("rb") as f:
        for i in z.infolist():
            if i.compress_type == zipfile.ZIP_STORED:
                f.seek(i.header_offset + 26)
                n, x = struct.unpack("<HH", f.read(4))
                name = i.filename
                if not i.flag_bits & 0x800:                 # USD 도구는 이름이 UTF-8 이라는 표시를 남기지 않는다
                    try:
                        name = name.encode("cp437").decode()
                    except UnicodeError:
                        pass
                out[_same(name)] = (i.header_offset + 30 + n + x, i.file_size)
    return out


def _same(name: str) -> str:
    return unicodedata.normalize("NFC", name).lower()


# ---- 한글·일본어 이름 ----
# tinyusdz 0.9.4 는 이름에 ASCII 가 아닌 글자가 있으면 파일을 거부한다(Blender 는 그런 이름을 그대로 내보내는 것이 기본값).
# 그때만 글자를 _u<16진수>_ 로 바꾼 사본을 메모리에 만들어 다시 읽고, 화면에 쓸 이름과 그림 경로는 되돌린다.
def _plain(raw: bytes) -> bytes:
    return re.sub(rb"[\x80-\xff]+", lambda m: b"_u" + m[0].hex().encode() + b"_", raw)


def _real(s: str) -> str:
    return re.sub(r"_u((?:[0-9a-f]{2})+)_", lambda m: bytes.fromhex(m[1]).decode("utf-8", "replace"), s)


def _unlz4(src: bytes, size: int) -> bytes:
    """LZ4 블록 풀기(이름 목록은 작아서 파이썬으로 충분하다)"""
    out, i = bytearray(), 0

    def more(k: int) -> int:                                # 15 면 뒤에 이어지는 바이트까지 더한 길이
        nonlocal i
        b = 255 if k == 15 else 0
        while b == 255:
            b = src[i]
            i += 1
            k += b
        return k

    while len(out) <= size:
        t = src[i]
        i += 1
        k = more(t >> 4)
        out += src[i:i + k]
        i += k
        if i >= len(src):
            return bytes(out)
        off = src[i] | src[i + 1] << 8
        i += 2
        k, p = more(t & 15) + 4, len(out) - off
        if p < 0 or not off:
            break
        out += out[p:p + k] if off >= k else (out[p:] * (k // off + 1))[:k]
    raise ValueError("LZ4")


def _ascii_names(data: bytes) -> bytes:
    """이름을 바꾼 USDC·USDA. 바꿀 것이 없으면 받은 그대로"""
    if not data.startswith(b"PXR-USDC"):
        return _plain(data)
    toc = struct.unpack_from("<q", data, 16)[0]
    secs = [list(struct.unpack_from("<16sqq", data, toc + 8 + 32 * i)) for i in range(struct.unpack_from("<Q", data, toc)[0])]
    s = next(x for x in secs if x[0].startswith(b"TOKENS\0"))
    count, size, packed = struct.unpack_from("<QQQ", data, s[1])
    old = _unlz4(data[s[1] + 25:s[1] + 24 + packed], min(size, 1 << 28))      # 맨 앞 바이트는 나눈 개수(2GB 이하면 0)
    new = _plain(old)
    if new == old:
        return data
    k = len(new) - 15                                       # 새 이름 목록: 압축하지 않고 글자만 담은 LZ4 블록을 파일 끝에 붙인다
    head = b"\0" + (b"\xf0" + b"\xff" * (k // 255) + bytes((k % 255,)) if k >= 0 else bytes((len(new) << 4,)))
    s[1], s[2] = len(data), 24 + len(head) + len(new)
    out = data[:16] + struct.pack("<q", s[1] + s[2]) + data[24:] + struct.pack("<QQQ", count, len(new), s[2] - 24) + head + new
    return out + struct.pack("<Q", len(secs)) + b"".join(struct.pack("<16sqq", *x) for x in secs)


def load(path: Path):
    import tinyusdz

    ext = path.suffix.lower().lstrip(".")
    b = Builder(ext.upper())
    members: dict[str, tuple[int, int]] = {}
    real = str                                              # 바꾼 이름을 되돌리는 함수
    data = path.read_bytes()                                # 경로 대신 내용을 넘긴다: 윈도우의 한글 경로를 라이브러리에 맡기지 않는다(더 빠르기도 하다)
    try:
        if ext == "usdz":
            members = _zip_members(path)
            at, n = next((v for k, v in members.items() if k.endswith((".usd", ".usdc", ".usda"))), (0, 0))     # 규격상 맨 앞 것이 장면
            data = data[at:at + n]
        kind = "usdc" if data.startswith(b"PXR-USDC") else "usda"
        try:
            stage = tinyusdz.load_bytes(data, kind)
        except tinyusdz.UsdError:
            new = _ascii_names(data)
            if new == data:
                raise
            stage, real = tinyusdz.load_bytes(new, kind), _real
        rs = tinyusdz.tydra.convert_to_render_scene(stage)
    except (tinyusdz.UsdError, zipfile.BadZipFile, OSError, struct.error) as e:
        raise ModelError("bad", str(e)) from None
    unit = float(stage.get_metadata("metersPerUnit") or 0.01)
    b.meta["unit"] = _UNITS.get(round(unit, 6), f"{unit:g} m")
    base = Z_UP if str(stage.get_metadata("upAxis") or "Y").upper().startswith("Z") else np.eye(4)
    finder, texs, imgs = TextureFinder(path), rs.textures(), rs.images()
    done: dict[int, int] = {}

    def image(k: int) -> int:
        if k not in done:
            name = real(imgs[k].asset_identifier).replace("\\", "/")
            key = _same(name).removeprefix("./")
            hit = next((m for n, m in members.items() if n == key or n.endswith("/" + key)), None)
            done[k] = b.image(name, (path, *hit), embedded=True) if hit else b.file_image(finder.find(name), name)
        return done[k]

    def tex(p) -> list | None:
        i = p.get("texture_id", -1) if p else -1
        if not 0 <= i < len(texs) or not 0 <= texs[i].texture_image_id < len(imgs):
            return None
        t = texs[i]
        xf = None
        if t.has_transform2d:                               # USD 는 v 가 아래에서 위로: 뒤집은 좌표로 옮긴다
            m = np.array(t.transform, np.float64).reshape(3, 3)
            (a, d, _0), (e, f, _1), (tx, ty, _2) = m
            xf = (a, -e, e + tx, -d, f, 1 - f - ty)
        return b.tex_ref(image(t.texture_image_id), 0, xf, (_WRAP.get(t.wrap_s, 0), _WRAP.get(t.wrap_t, 0)))

    mats = []
    for m in rs.materials():
        s = m.preview_surface or {}

        def val(key, d, s=s):
            return s[key]["value"] if key in s and s[key].get("value") is not None else d

        tx = {"base": tex(s.get("diffuse_color")), "rough": tex(s.get("roughness")), "metal": tex(s.get("metallic")), "normal": tex(s.get("normal")),
              "emis": tex(s.get("emissive_color")), "occ": tex(s.get("occlusion")), "opac": tex(s.get("opacity"))}
        a = 1.0 if tx["opac"] else float(val("opacity", 1.0))
        cut = float(val("opacity_threshold", 0.0))
        mats.append(b.material(real(m.name), [*((1, 1, 1) if tx["base"] else val("diffuse_color", (0.8, 0.8, 0.8))), a],
                               1.0 if tx["metal"] else val("metallic", 0.0), 1.0 if tx["rough"] else val("roughness", 0.5),
                               (1, 1, 1) if tx["emis"] else val("emissive_color", (0, 0, 0)),
                               "mask" if cut > 0 else "blend" if tx["opac"] or a < 0.996 else "opaque", cut or 0.5, tex=tx))
    meshes, geo = rs.meshes(), {}

    def shape(k: int):
        m = meshes[k]
        pos = np.asarray(m.points).reshape(-1, 3)
        idx = np.asarray(m.face_vertex_indices).astype(np.int64)
        count = np.asarray(m.face_vertex_counts).astype(np.int64)
        if len(idx) != int(count.sum()) or (len(idx) and idx.max() >= len(pos)):
            raise ModelError("bad", "면 번호")
        begin = np.concatenate([[0], np.cumsum(count)[:-1]]).astype(np.int64)
        tri, _o = triangulate(begin, count, pos[idx])
        if not m.is_right_handed:
            tri = tri[:, ::-1]
        nrm = np.asarray(m.normals).reshape(-1, 3) if m.normals is not None else None
        uv = np.asarray(m.texcoord(0)).reshape(-1, 2) if 0 in m.texcoord_slot_ids() else None
        edge = face_edges(begin, count, len(idx)) if len(count) and count.max() > 3 else None
        per_corner = [x is not None and len(x) == len(idx) != len(pos) for x in (nrm, uv)]
        if any(per_corner):                                  # 모서리마다 값이 다른 경우: 펼친다
            nrm, uv = (x if x is None or c else x[idx] for x, c in zip((nrm, uv), per_corner))
            pos = pos[idx]
        else:
            tri, edge = idx[tri], None if edge is None else idx[edge]
        if uv is not None and len(uv) == len(pos):
            uv = np.stack([uv[:, 0], 1 - uv[:, 1]], 1).astype(np.float32)
        else:
            uv = None
        return pos, tri, nrm if nrm is not None and len(nrm) == len(pos) else None, uv, edge

    stack = [(n, 0) for n in reversed(rs.nodes())]
    while stack:
        n, depth = stack.pop()
        if n.node_type == "mesh" and 0 <= n.content_id < len(meshes):
            k = n.content_id
            m = meshes[k]
            if k not in geo:
                geo[k] = shape(k)
            pos, tri, nrm, uv, edge = geo[k]
            mat = mats[m.material_id] if 0 <= m.material_id < len(mats) else -1
            col = linear_colors(np.broadcast_to(np.float32(m.display_color), (len(pos), 3))) if mat < 0 else None
            b.meta["objects"] += 1
            b.add(pos, tri, nrm=nrm, uv0=uv, col=col, mat=mat, edge=edge, world=base @ np.array(n.global_matrix, np.float64).T)
        if depth < 512:
            stack += [(c, depth + 1) for c in reversed(n.children())]
    if not b._chunks:
        raise ModelError("empty")
    if b.meta["tex_missing"]:
        b.note("tex_missing", b.meta["tex_missing"])
    elif not mats:
        b.note("no_material")
    return b.finish(), None
