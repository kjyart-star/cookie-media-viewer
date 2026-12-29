"""3D 장면 자료: 로더들이 Builder 에 조각을 넣고, finish() 가 재질별로 합친 Model 하나를 만든다. Qt·GL 의존 없음.

약속: 오른손 좌표·Y 가 위·+Z 가 앞, 텍스처 v 는 그림 위쪽이 0(glTF 와 같음), 행렬은 열벡터(p' = M p), 정점색은 선형 16비트.
합치는 이유: 파이썬에서 그리기 호출은 물체 수만큼 느려진다. 정지한 물체는 월드 좌표로 구워 재질 수만큼만 그린다."""
from __future__ import annotations

import os
import threading
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

TRI, LINE, POINT = 0, 1, 2
MAX_TRIS = 20_000_000          # 이보다 크면 그리지 않고 알린다
GRAY = (0.30, 0.31, 0.33)      # 재질 정보가 없는 면의 색(선형)
TEX_SLOTS = ("base", "rough", "metal", "normal", "emis", "occ", "opac")


class ModelError(Exception):
    """code 는 화면 문구를 고르는 열쇠(model_text 의 m3d.err.<code>), detail 은 기록용"""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code, self.detail = code, detail


@dataclass
class Model:
    meta: dict                                             # JSON 으로 옮길 수 있는 것만
    arr: dict[str, np.ndarray] = field(default_factory=dict)


def _srgb_table() -> np.ndarray:
    x = np.arange(256) / 255.0
    return (np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4) * 65535).round().astype(np.uint16)


SRGB16 = _srgb_table()         # sRGB 8비트 -> 선형 16비트


def srgb_colors(rgb8: np.ndarray, alpha8: np.ndarray | None = None) -> np.ndarray:
    """(n,3) sRGB 8비트 -> (n,4) 선형 16비트"""
    out = np.full((len(rgb8), 4), 65535, np.uint16)
    out[:, :3] = SRGB16[rgb8]
    if alpha8 is not None:
        out[:, 3] = alpha8.astype(np.uint16) * 257
    return out


def linear_colors(c: np.ndarray) -> np.ndarray:
    """(n,3|4) 선형 0~1 실수 -> (n,4) 선형 16비트"""
    out = np.full((len(c), 4), 65535, np.uint16)
    out[:, :c.shape[1]] = (np.clip(np.nan_to_num(c), 0, 1) * 65535).round()
    return out


# ---------------- 행렬 ----------------
def quat_matrix(q: np.ndarray) -> np.ndarray:
    """(..., 4) xyzw -> (..., 3, 3)"""
    q = np.asarray(q, np.float64)
    q = q / np.maximum(np.linalg.norm(q, axis=-1, keepdims=True), 1e-20)
    x, y, z, w = np.moveaxis(q, -1, 0)
    m = np.empty(q.shape[:-1] + (3, 3))
    m[..., 0, 0], m[..., 0, 1], m[..., 0, 2] = 1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)
    m[..., 1, 0], m[..., 1, 1], m[..., 1, 2] = 2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)
    m[..., 2, 0], m[..., 2, 1], m[..., 2, 2] = 2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)
    return m


def trs_matrix(t, r, s) -> np.ndarray:
    """이동(...,3)·회전 xyzw(...,4)·크기(...,3) -> (...,4,4). 앞쪽 차원은 서로 늘려 맞춘다."""
    t, s, rm = np.asarray(t, np.float64), np.asarray(s, np.float64), quat_matrix(r)
    shape = np.broadcast_shapes(t.shape[:-1], s.shape[:-1], rm.shape[:-2])
    m = np.zeros(shape + (4, 4))
    m[..., :3, :3] = rm * s[..., None, :]
    m[..., :3, 3] = t
    m[..., 3, 3] = 1
    return m


Z_UP = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], np.float64)   # Z 가 위인 파일 -> Y 가 위


# ---------------- 면 나누기 ----------------
def _ear_clip(p: np.ndarray) -> list[tuple[int, int, int]]:
    """평면에 눕힌 오목 다각형(n,2, 반시계) -> 삼각형. 꼬인 다각형은 남은 것을 부채꼴로."""
    pts = p.tolist()
    ring = list(range(len(pts)))
    out = []

    def cross(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    while len(ring) > 3:
        for k in range(len(ring)):
            i, j, m = ring[k - 1], ring[k], ring[(k + 1) % len(ring)]
            a, b, c = pts[i], pts[j], pts[m]
            if cross(a, b, c) <= 0:
                continue
            if any(cross(a, b, q) >= 0 and cross(b, c, q) >= 0 and cross(c, a, q) >= 0
                   for r in ring if r not in (i, j, m) for q in (pts[r],) if q not in (a, b, c)):
                continue
            out.append((i, j, m))
            del ring[k]
            break
        else:
            break
    out += [(ring[0], ring[k], ring[k + 1]) for k in range(1, len(ring) - 1)]
    return out


def triangulate(begin: np.ndarray, count: np.ndarray, corner_pos: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """면(첫 모서리 번호, 모서리 수) -> (삼각형의 모서리 번호 (m,3), 그 삼각형이 속한 면 번호 (m,)). 원래 면 순서를 지킨다."""
    begin, count = begin.astype(np.int64), count.astype(np.int64)
    if len(count) and (count == 3).all():
        return begin[:, None] + np.arange(3), np.arange(len(count))
    tris, owner = [], []
    f = np.flatnonzero(count == 3)
    tris.append(begin[f][:, None] + np.arange(3))
    owner.append(f)
    f = np.flatnonzero(count == 4)
    if len(f):
        b = begin[f]
        p0, p1, p2, p3 = (corner_pos[b + k].astype(np.float64) for k in range(4))
        n1, n2 = np.cross(p1 - p0, p2 - p0), np.cross(p2 - p0, p3 - p0)
        a = ((n1 * n2).sum(1) < 0).astype(np.int64)        # 0-2 로 자르면 뒤집히는 오목 사각형은 1-3 으로
        for x, y, z in ((0, 1, 2), (0, 2, 3)):
            tris.append(np.stack([b + (a + x) % 4, b + (a + y) % 4, b + (a + z) % 4], 1))
            owner.append(f)
    for n in np.unique(count[count > 4]).tolist():
        f = np.flatnonzero(count == n)
        b = begin[f]
        p = corner_pos[b[:, None] + np.arange(n)].astype(np.float64)       # (면, n, 3)
        q = np.roll(p, -1, 1)
        nrm = np.cross(p, q).sum(1)                                        # 뉴웰 법선
        turn = (np.cross(q - p, np.roll(q, -1, 1) - q) * nrm[:, None]).sum(2)
        concave = (turn < -1e-9 * np.abs(turn).max(1, keepdims=True)).any(1) if n <= 512 else np.zeros(len(f), bool)
        for k in range(1, n - 1):
            tris.append(np.stack([b, b + k, b + k + 1], 1)[~concave])
            owner.append(f[~concave])
        for i in np.flatnonzero(concave).tolist():
            ax = int(np.abs(nrm[i]).argmax())
            uv = p[i][:, [(ax + 1) % 3, (ax + 2) % 3]]
            t = np.array(_ear_clip(uv if nrm[i][ax] > 0 else uv * (-1, 1)), np.int64).reshape(-1, 3)
            tris.append(b[i] + t)
            owner.append(np.full(len(t), f[i]))
    t, o = np.concatenate(tris), np.concatenate(owner)
    order = np.argsort(o, kind="stable")
    return t[order], o[order]


def face_edges(begin: np.ndarray, count: np.ndarray, n_corner: int) -> np.ndarray:
    """면 테두리 선(모서리 번호 쌍, 납작하게). 와이어프레임에서 삼각형이 아니라 원래 면 구조를 보여 주려고."""
    nxt = np.arange(1, n_corner + 1, dtype=np.uint32)
    ok = count > 0
    nxt[(begin.astype(np.int64) + count - 1)[ok]] = begin[ok]
    return np.stack([np.arange(n_corner, dtype=np.uint32), nxt], 1).ravel()


def smooth_normals(pos: np.ndarray, tri: np.ndarray) -> np.ndarray:
    """면적 가중 정점 법선"""
    a, b, c = (pos[tri[:, k]].astype(np.float64) for k in range(3))
    fn = np.cross(b - a, c - a)
    out = np.zeros((len(pos), 3))
    for k in range(3):
        for ax in range(3):
            out[:, ax] += np.bincount(tri[:, k], fn[:, ax], minlength=len(pos))
    return (out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-20)).astype(np.float32)


def skin(pos: np.ndarray, jnt: np.ndarray, wgt: np.ndarray, pal: np.ndarray, vec: bool = False) -> np.ndarray:
    """정점을 관절 행렬(P,3|4,4)로 옮긴다(움직임이 없는 뼈대·경계 상자 계산용). vec 이면 방향만."""
    out = np.zeros((len(pos), 3))
    for k in range(4):
        m = pal[jnt[:, k]]
        v = np.einsum("nij,nj->ni", m[:, :3, :3], pos)
        out += wgt[:, k:k + 1] * (v if vec else v + m[:, :3, 3])
    return out.astype(np.float32)


# ---------------- 텍스처 찾기 ----------------
_IMAGE_EXT = ("png", "jpg", "jpeg", "tga", "webp", "tif", "tiff", "bmp", "dds", "psd")
DRIVE_WAIT = 8.0               # 네트워크 드라이브가 이 안에 답하지 않으면 거기 있는 그림은 건너뛴다(초). 잠자던 NAS 가 디스크를 깨우는 데 몇 초 걸린다


def _drive_type(drive: str) -> int:
    import ctypes

    return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\")


class TextureFinder:
    """FBX·OBJ·DAE 가 적어 둔 텍스처 경로는 만든 사람 컴퓨터의 것이 많다. 모델 옆과 가까운 폴더에서 이름으로 찾는다.
    네트워크 경로(\\\\서버)·주소는 열지 않는다(윈도우에서 파일을 여는 것만으로 로그인 정보가 새어 나갈 수 있다)."""

    def __init__(self, model: Path):
        self.base = model.parent
        self.stem = model.stem
        self._index: dict[str, str] | None = None
        self._drives = {os.path.splitdrive(str(model))[0].upper(): True}
        self.timed_out = False                               # 답이 없어 건너뛴 드라이브가 있다: 나중에 깨어나면 결과가 달라질 수 있다

    def _answers(self, path: str) -> bool:
        """윈도우: 끊긴 네트워크 드라이브(Q: 등)는 파일 하나를 확인하는 데 20초쯤 멈춘다. 드라이브마다 한 번만, 짧게 확인하고 답이 없으면 건너뛴다.
        이 컴퓨터에 달린 디스크는 잠들어 있다 깨어날 수 있어 끝까지 기다린다."""
        d = os.path.splitdrive(path)[0].upper()
        if d not in self._drives:
            local, done = threading.Event(), threading.Event()

            def ask():
                if d and _drive_type(d) not in (1, 4):       # 1 없는 드라이브, 4 네트워크
                    local.set()
                os.path.exists(d + "/")
                done.set()
            threading.Thread(target=ask, daemon=True).start()
            self._drives[d] = done.wait(DRIVE_WAIT) or local.is_set() and done.wait()
            self.timed_out |= not self._drives[d]
        return self._drives[d]

    @staticmethod
    def _key(name: str) -> str:
        return unicodedata.normalize("NFC", name).lower()

    def _names(self) -> dict[str, str]:
        if self._index is None:
            idx: dict[str, str] = {}
            dirs = [self.base]

            def folders(d):                               # scandir: 파일이 수만 개인 폴더에서 하나씩 다시 물어보지 않게
                with os.scandir(d) as it:
                    return sorted((e for e in it if e.is_dir()), key=lambda e: os.path.normcase(e.name))
            try:
                dirs += [e for e in folders(self.base) if not e.name.startswith(".")][:60]
                dirs += [e for e in folders(self.base.parent) if e.name.lower() in
                         ("textures", "texture", "tex", "maps", "images", "materials")]
            except OSError:
                pass
            for d in dirs:
                try:
                    with os.scandir(d) as it:
                        for n, e in enumerate(it):
                            if n > 5000:
                                break
                            idx.setdefault(self._key(e.name), e.path)
                except OSError:
                    continue
            self._index = idx
        return self._index

    def find(self, *names: str) -> str | None:
        for raw in names:
            s = (raw or "").strip().replace("\\", "/")
            if not s or s.startswith("//") or "://" in s:
                continue
            absolute = s.startswith("/") or s[1:2] == ":"
            p = Path(s) if absolute else self.base / s
            try:
                if (not absolute or self._answers(s)) and p.is_file():
                    return str(p)
            except (OSError, ValueError):
                pass
        idx = self._names()
        keys = [k for k in (self._key((raw or "").replace("\\", "/").rsplit("/", 1)[-1]) for raw in names) if k]
        for k in keys:
            if k in idx:
                return idx[k]
        for k in keys:                                    # 확장자만 다른 그림(tga 를 png 로 바꿔 둔 경우 등)
            stem = k.rsplit(".", 1)[0]
            for e in _IMAGE_EXT:
                if f"{stem}.{e}" in idx:
                    return idx[f"{stem}.{e}"]
        return None


# ---------------- 장면 조립 ----------------
class Builder:
    def __init__(self, fmt: str, unit: str = ""):
        self.meta = {"format": fmt, "unit": unit, "materials": [], "images": [], "parts": [], "notes": [], "anims": [], "morphs": [],
                     "objects": 0, "verts": 0, "tris": 0, "tex_embedded": 0, "tex_missing": 0}
        self.arr: dict[str, np.ndarray] = {}
        self._chunks: list[dict] = []
        self._files: dict[str, int] = {}
        self.pal0: np.ndarray | None = None         # 움직이는 장면의 처음 자세(P,4,4)

    # ---- 재질·그림 ----
    def material(self, name: str = "", base=(0.8, 0.8, 0.8, 1.0), metal=0.0, rough=0.6, emis=(0.0, 0.0, 0.0), alpha="opaque", cutoff=0.5,
                 two_sided=True, unlit=False, normal_scale=1.0, occ=1.0, tex: dict | None = None) -> int:
        """tex: 칸 이름(TEX_SLOTS) -> tex_ref(). 투명 그림이 색 그림과 같은 파일이면(PNG 하나에 색+알파) 색 그림의 알파를 쓴다."""
        b = [float(x) for x in base][:4]
        if tex and tex.get("base") and tex.get("opac") and tex["base"][0] == tex["opac"][0]:
            tex = tex | {"opac": None}
        self.meta["materials"].append({
            "name": name, "base": b + [1.0] * (4 - len(b)), "metal": float(metal), "rough": float(rough), "emis": [float(x) for x in emis][:3],
            "alpha": alpha, "cutoff": float(cutoff), "two_sided": bool(two_sided), "unlit": bool(unlit),
            "normal_scale": float(normal_scale), "occ": float(occ), "tex": {k: v for k, v in (tex or {}).items() if v is not None}})
        return len(self.meta["materials"]) - 1

    def image(self, name: str = "", src: tuple | None = None, blob: bytes | None = None, embedded: bool = False) -> int:
        """src=(파일 경로, 시작, 길이): 큰 그림은 복사하지 않고 자리만 넘긴다(화면 쪽 스레드가 직접 읽어 푼다). blob 은 파일 안에서 꺼낸 바이트."""
        i = len(self.meta["images"])
        d = {"name": name}
        if blob is not None:
            d["blob"] = f"img{i}"
            self.arr[f"img{i}"] = np.frombuffer(blob, np.uint8)
        elif src is not None:
            d["src"] = [str(src[0]), int(src[1]), int(src[2])]
        else:
            self.meta["tex_missing"] += 1
        self.meta["tex_embedded"] += int(embedded)
        self.meta["images"].append(d)
        return i

    def file_image(self, path: str | None, name: str) -> int:
        """바깥 그림 파일. 같은 파일을 여러 재질·칸이 쓰면 한 번만 읽는다. path 가 None 이면 못 찾은 것"""
        if path is None:
            return self.image(name)
        if path not in self._files:
            self._files[path] = self.image(name, (path, 0, os.path.getsize(path)))
        return self._files[path]

    @staticmethod
    def tex_ref(image: int, uvset: int = 0, xf=None, wrap=(0, 0), nearest=False) -> list:
        """xf: uv' = (a b tx; c d ty) uv 를 (a, b, tx, c, d, ty) 로. wrap: 0 반복 1 끝색 2 거울"""
        return [int(image), int(uvset), None if xf is None else [float(v) for v in xf], int(wrap[0]), int(wrap[1]), bool(nearest)]

    def note(self, code: str, n: int = 0):
        """화면에 짧게 알릴 것(회색으로 보이는 이유 등). 문구는 model_text 의 m3d.note.<code>"""
        if all(c != code for c, _n in self.meta["notes"]):
            self.meta["notes"].append([code, int(n)])

    # ---- 형태 ----
    def add(self, pos, idx=None, *, nrm=None, uv0=None, uv1=None, col=None, mat: int = -1, kind: int = TRI, world=None, edge=None,
            jnt=None, wgt=None) -> int:
        """정점 묶음 하나. idx 는 None(순서대로) · 번호 배열 · [(재질, 번호 배열), ...](한 정점 묶음을 여러 재질이 나눠 씀).
        world 가 있으면 월드 좌표로 굽는다. 반환: 묶음 번호(모프용)"""
        pos = np.asarray(pos, np.float32).reshape(-1, 3)
        groups = idx if isinstance(idx, list) else [(mat, np.arange(len(pos), dtype=np.uint32) if idx is None else idx)]
        groups = [(m, np.asarray(t).astype(np.uint32, copy=False).ravel()) for m, t in groups]
        if any(len(t) and int(t.max()) >= len(pos) for _m, t in groups):
            raise ModelError("bad", "정점 번호가 범위를 벗어남")
        if world is not None and not np.array_equal(world, np.eye(4)):
            m = np.asarray(world, np.float64)[:3]
            pos = (pos @ m[:, :3].T + m[:, 3]).astype(np.float32)
            det = np.linalg.det(m[:, :3])
            if nrm is not None and abs(det) > 1e-30:
                nrm = np.asarray(nrm, np.float32) @ (np.linalg.inv(m[:, :3]) * abs(det) ** (1 / 3))
            if det < 0 and kind == TRI:           # 뒤집힌 물체: 면 방향을 되돌린다(한쪽 면 재질이 사라지지 않게)
                groups = [(k, t.reshape(-1, 3)[:, ::-1].ravel()) for k, t in groups]
        self._chunks.append({"pos": pos, "groups": groups, "nrm": nrm, "uv0": uv0, "uv1": uv1, "col": col, "kind": kind, "edge": edge,
                             "jnt": jnt, "wgt": wgt})
        return len(self._chunks) - 1

    def finish(self) -> Model:
        meta, arr, ch = self.meta, self.arr, self._chunks
        meta["tris"] = sum(len(t) // 3 for c in ch if c["kind"] == TRI for _m, t in c["groups"])
        if meta["tris"] > MAX_TRIS:
            raise ModelError("too_big", str(meta["tris"]))
        if any(m < 0 for c in ch for m, _t in c["groups"]):
            d = meta["default_material"] = self.material(base=(*GRAY, 1.0))
            for c in ch:
                c["groups"] = [(d if m < 0 else m, t) for m, t in c["groups"]]
        if not meta["verts"]:
            meta["verts"] = sum(len(c["pos"]) for c in ch)
        first = np.cumsum([0] + [len(c["pos"]) for c in ch]).tolist()
        meta["first_vertex"] = first[:-1]                              # 묶음 번호 -> 합친 배열에서의 자리(모프용)
        if not first[-1]:
            meta["bounds"] = [[-0.5] * 3, [0.5] * 3]
            return Model(meta, arr)
        pos = np.concatenate([c["pos"] for c in ch])
        bad = ~np.isfinite(pos).all(1)
        if bad.any():
            pos[bad] = 0
        arr["pos"] = pos

        def attr(name, width, dtype, fill):
            if any(c[name] is not None for c in ch):
                arr[name] = np.concatenate([np.asarray(c[name], dtype).reshape(-1, width) if c[name] is not None
                                            else np.broadcast_to(np.asarray(fill, dtype), (len(c["pos"]), width)) for c in ch])
                if len(arr[name]) != len(pos):
                    raise ModelError("bad", f"{name} 개수")

        attr("nrm", 3, np.float32, 0)              # 0 인 법선은 셰이더가 면 법선으로 그린다
        attr("uv0", 2, np.float32, 0)
        attr("uv1", 2, np.float32, 0)
        attr("col", 4, np.uint16, 65535)
        attr("jnt", 4, np.uint16, 0)
        attr("wgt", 4, np.float32, (1, 0, 0, 0))
        for k in ("nrm", "uv0", "uv1"):
            if k in arr and not np.isfinite(arr[k]).all():
                arr[k] = np.nan_to_num(arr[k], nan=0.0, posinf=0.0, neginf=0.0)
        blend = [m["alpha"] == "blend" for m in meta["materials"]]
        todo = sorted(((blend[m], 0 if blend[m] else m, c["kind"], i, m, t) for i, c in enumerate(ch) for m, t in c["groups"] if len(t)),
                      key=lambda x: x[:4])
        idx, at = [], 0
        for see, _k, kind, i, m, t in todo:
            idx.append(t + np.uint32(first[i]))
            last = meta["parts"][-1] if meta["parts"] else None
            if last and not see and last[0] == m and last[3] == kind:
                last[2] += len(t)
            else:
                p = ch[i]["pos"]
                mid = np.nan_to_num((p.min(0) + p.max(0)) / 2, posinf=0.0, neginf=0.0)
                meta["parts"].append([m, at, len(t), kind, *map(float, mid)])
            at += len(t)
        arr["idx"] = np.concatenate(idx) if idx else np.zeros(0, np.uint32)
        if any(c["edge"] is not None for c in ch):
            edges = []
            for i, c in enumerate(ch):
                if c["kind"] == TRI:
                    es = [c["edge"]] if c["edge"] is not None else [t.reshape(-1, 3)[:, [0, 1, 1, 2, 2, 0]].ravel() for _m, t in c["groups"]]
                    edges += [np.asarray(e, np.uint32) + np.uint32(first[i]) for e in es]
            arr["edge"] = np.concatenate(edges)
        shown = pos
        if self.pal0 is not None and "jnt" in arr:
            arr["pal0"] = self.pal0[:, :3, :].astype(np.float32)
            shown = skin(pos, arr["jnt"], arr["wgt"], self.pal0)
        good = shown[~bad & np.isfinite(shown).all(1)]
        lo, hi = (good.min(0), good.max(0)) if len(good) else (np.full(3, -0.5), np.full(3, 0.5))
        meta["bounds"] = [[float(x) for x in lo], [float(x) for x in hi]]
        return Model(meta, arr)
