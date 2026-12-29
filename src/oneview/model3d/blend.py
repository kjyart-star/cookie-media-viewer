"""BLEND: 파일 안 미리보기 그림(TEST 블록)을 바로 보여 주고, 설치된 Blender 가 있으면 창 없이 변환해 3D 로 보여 준다.

미리보기는 Blender 없이 읽는다(압축 안 함·gzip·zstd, 5.0 의 새 머리 형식 포함). 다만 스크립트로 저장한 파일에는 미리보기가 없다.
변환은 파일 안 스크립트를 실행하지 않는 설정으로만 돌리고, 결과를 캐시에 두어 다시 열 때는 바로 나온다."""
from __future__ import annotations

import gzip
import os
import re
import struct
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from . import wire
from .scene import Model, ModelError

HEAD = 8 * 1024 * 1024         # 미리보기는 파일 맨 앞에 있다: 여기까지만 푼다
MAX_SIDE = 4096
CACHE_EXT = ".1.cmv3d"         # blender_dump.py 나 wire 형식을 바꾸면 숫자를 올린다(옛 변환 결과를 쓰지 않게)


def _head(path: Path) -> bytes:
    with path.open("rb") as f:
        magic = f.read(4)
        f.seek(0)
        if magic == b"\x28\xb5\x2f\xfd":
            from compression import zstd

            g = zstd.open(f, "rb")
        elif magic[:2] == b"\x1f\x8b":
            g = gzip.open(f, "rb")
        else:
            g = f
        try:
            return g.read(HEAD)
        except Exception as e:  # noqa: BLE001  (손상된 압축: 종류가 여러 가지다)
            raise ModelError("bad", f"{type(e).__name__}: {e}") from None


def read_preview(path: Path) -> tuple[str, np.ndarray | None]:
    """(Blender 버전, 그림 (h, w, 4) RGBA 위에서 아래로 | None)"""
    d = _head(path)
    if d[:7] != b"BLENDER" or len(d) < 17:
        raise ModelError("bad", "BLEND 머리 없음")
    if d[7:9].isdigit():                                    # 5.0~: BLENDER17-01v0500 + 큰 블록 머리(code, sdna, old, len, nr)
        o, ver, st, at = int(d[7:9]), d[13:17].decode("ascii", "replace"), "<iiqqq", 3
        ver = f"{int(ver[:2])}.{int(ver[2:])}" if ver.isdigit() else ver
    else:
        e = "<" if d[8:9] == b"v" else ">"
        o, ver, st, at = 12, d[9:12].decode("ascii", "replace"), e + ("iiiii" if d[7:8] == b"_" else "iiqii"), 1
        ver = f"{ver[0]}.{int(ver[1:])}" if ver.isdigit() else ver
    n = struct.calcsize(st)
    while o + n <= len(d):
        code, size = d[o:o + 4], struct.unpack_from(st, d, o)[at]
        o += n
        if code == b"TEST" and o + 8 <= len(d):
            w, h = struct.unpack_from(st[0] + "ii", d, o)
            if 0 < w <= MAX_SIDE and 0 < h <= MAX_SIDE and o + 8 + w * h * 4 <= len(d):
                return ver, np.frombuffer(d, np.uint8, w * h * 4, o + 8).reshape(h, w, 4)[::-1].copy()
            break
        if code not in (b"REND", b"TEST") or size < 0:      # 미리보기는 REND 다음에만 온다: 그 뒤는 볼 필요가 없다
            break
        o += size
    return ver, None


def load(path: Path):
    """미리보기만 담은 Model. 3D 는 화면이 convert() 로 따로 부른다."""
    ver, img = read_preview(path)
    m = Model({"format": "BLEND", "unit": "", "materials": [], "images": [], "parts": [], "notes": [], "anims": [], "morphs": [], "objects": 0, "verts": 0,
               "tris": 0, "tex_embedded": 0, "tex_missing": 0, "bounds": [[-0.5] * 3, [0.5] * 3], "preview_only": True, "app": f"Blender {ver}"})
    if img is not None:
        m.arr["preview"] = img
    return m, None


# ---------------- Blender 로 변환 ----------------
def find_blender() -> tuple[str, tuple[int, int]] | None:
    """(실행 파일, (주, 부) 버전). 여러 개면 가장 새것. CMV_BLENDER 로 지정할 수 있다."""
    found = []
    if os.environ.get("CMV_BLENDER"):
        found.append(Path(os.environ["CMV_BLENDER"]))
    elif sys.platform == "darwin":
        for d in (Path("/Applications"), Path.home() / "Applications"):
            found += [a / "Contents/MacOS/Blender" for a in d.glob("Blender*.app")]
    elif os.name == "nt":
        for k in ("ProgramFiles", "ProgramW6432", "LOCALAPPDATA"):
            if os.environ.get(k):
                found += Path(os.environ[k]).glob("Blender Foundation/Blender*/blender.exe")
                found += Path(os.environ[k]).glob("Programs/Blender Foundation/Blender*/blender.exe")
    best = None
    for exe in found:
        if exe.is_file():
            res = exe.parent.parent / "Resources" if sys.platform == "darwin" else exe.parent      # 옆의 「5.0」 폴더 이름이 버전이다
            vs = [tuple(map(int, e.name.split("."))) for e in res.iterdir() if re.fullmatch(r"\d+\.\d+", e.name)] if res.is_dir() else []
            v = max(vs, default=(0, 0))
            if best is None or v > best[1]:
                best = (str(exe), v)
    return best


def command(exe: str, version: tuple[int, int], src: Path, dst: Path) -> list[str]:
    """안전 설정: 사용자 설정·애드온 무시, 파일 안 파이썬(드라이버·등록된 글) 실행 금지, 네트워크 금지, 소리 장치 안 엶"""
    script = Path(__file__).with_name("blender_dump.py")
    return [exe, "--background", "--factory-startup", "--disable-autoexec", *(["--offline-mode"] if version >= (4, 2) else []), "-noaudio",
            "--python-exit-code", "7", "--python", str(script), "--", str(src), str(dst)]


def stages(out: bytes, begin: float, end: float) -> str:
    """blender_dump.py 가 찍은 단계 시각 -> 「start 0.4 import 0.1 open 0.0 shape 1.7 … exit 0.1」(초). 도중에 멈췄으면 마지막이 「stuck 」이다."""
    r, extra, last = [], "", begin
    for ln in out.decode("utf-8", "replace").splitlines():
        if m := re.fullmatch(r"CMV (\w+) ([\d.]+)", ln):
            r.append(f"{m[1]} {float(m[2]) - last:.1f}")
            last = float(m[2])
        elif ln.startswith("CMV+ "):
            extra = f" ({ln[5:]})"
    return " ".join([*r, f"{'exit' if r and r[-1].startswith('save ') else 'stuck'} {end - last:.1f}"]) + extra


def convert(path: Path, dst: Path, on_start=lambda p: None, timeout: float = 180.0) -> Model:
    """dst(캐시 파일)에 변환해 Model 로 돌려준다. 이미 있으면 바로 읽는다. on_start(Popen) 으로 중간에 끌 수 있게 넘겨준다.
    방금 변환했으면 단계별 시간이 meta["stages"], 실패하면 ModelError 의 detail 에 있다."""
    took = None
    if not dst.is_file():
        b = find_blender()
        if b is None:
            raise ModelError("no_blender")
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp, out = dst.with_suffix(f".{os.getpid()}.part"), dst.with_suffix(f".{os.getpid()}.out")
        begin, late = time.time(), False
        try:
            with out.open("wb") as f:
                p = subprocess.Popen(command(*b, path, tmp), stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            on_start(p)
            try:
                code = p.wait(timeout)
            except subprocess.TimeoutExpired:
                late = True
                p.kill()
                code = p.wait()
            took = f"blender {b[1][0]}.{b[1][1]} " + stages(out.read_bytes(), begin, time.time())
        finally:
            out.unlink(missing_ok=True)
        if late or code != 0 or not tmp.is_file():
            tmp.unlink(missing_ok=True)
            raise ModelError("blender_timeout" if late else "blender_failed", f"code {code} {took}")
        try:
            m = read_cache(tmp)
        except ModelError:
            os.replace(tmp, dst)                             # 보여 줄 형태가 없는 파일: 다시 열어도 같은 답
            raise
        if m.meta.get("no_cache"):                           # 답 없는 드라이브의 그림을 건너뛰었다: 드라이브가 깨어난 뒤 다시 열면 새로 변환하게
            tmp.unlink(missing_ok=True)
        else:
            os.replace(tmp, dst)
        m.meta["stages"] = took
        return m
    return read_cache(dst)


def read_cache(dst: Path) -> Model:
    """변환해 둔 결과 읽기(Blender 를 띄우지 않는다)"""
    with dst.open("rb") as f:
        got = wire.read(f)
    if got is None:
        raise ModelError("blender_failed", "빈 결과")
    if not got[1]["parts"]:
        raise ModelError("empty")
    return Model(got[1], got[2])
