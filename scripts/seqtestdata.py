"""시퀀스 캐시 점검용 작은 테스트 데이터 만들기(pytest 와 uicheck 공용). 앱 코드가 아니다.
 - natural_frame: 부드러운 그라데이션 + 도형 + 살짝 잡음(실제 사진처럼 색이 완만한 영상. 그레인만 있는 영상은 크로마 업샘플 차이를 과장한다)
 - write_seq: JPG/PNG 번호 시퀀스, write_exr: half EXR(비압축·ZIPS·ZIP)"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

import numpy as np


def natural_frame(i: int, w: int, h: int) -> np.ndarray:
    """(h, w, 3) uint8"""
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    r = 40 + 170 * (x / w) + 30 * np.sin(i * 0.4)
    g = 60 + 150 * (y / h)
    b = 200 - 120 * (x / w) * (y / h) + 20 * np.cos(i * 0.3)
    img = np.stack([r, g, b], -1)
    cx, cy = w * (0.3 + 0.02 * i), h * 0.5
    rr = np.hypot(x - cx, y - cy)

    def soft(d):    # 가장자리를 3픽셀쯤 부드럽게(실제 사진의 경계처럼. 1픽셀 계단 경계는 크로마 업샘플러 차이를 과장한다)
        return np.clip(0.5 - d / 3.0, 0.0, 1.0)[..., None]

    img = img * (1 - soft(rr - h * 0.22)) + np.array((235, 90, 60), np.float32) * soft(rr - h * 0.22)
    rect = np.maximum(abs(x - w * 0.7) - w * 0.08, abs(y - h * 0.4) - h * 0.2)
    img = img * (1 - soft(rect)) + np.array((30, 200, 120), np.float32) * soft(rect)
    rng = np.random.default_rng(i)
    img += rng.normal(0, 1.5, img.shape)
    return np.clip(img, 0, 255).astype(np.uint8)


def write_seq(folder, n: int, w: int, h: int, ext: str = "jpg", quality: int = 92) -> list[Path]:
    from PIL import Image

    d = Path(folder)
    d.mkdir(parents=True, exist_ok=True)
    out = []
    for i in range(n):
        p = d / f"fr_{i + 1:04d}.{ext}"
        im = Image.fromarray(natural_frame(i, w, h))
        if ext in ("jpg", "jpeg"):
            im.save(p, quality=quality)
        else:
            im.save(p)
        out.append(p)
    return out


def _attr(name: str, typ: str, val: bytes) -> bytes:
    return name.encode() + b"\0" + typ.encode() + b"\0" + struct.pack("<i", len(val)) + val


def write_exr(path, rgb: np.ndarray, compression: str = "zip") -> Path:
    """rgb: (h, w, 3) float(선형). half 로 쓴다. compression: none / zips / zip. 채널은 B,G,R(알파벳순)."""
    h, w, _ = rgb.shape
    code, per = {"none": (0, 1), "zips": (2, 1), "zip": (3, 16)}[compression]
    half = rgb.astype(np.float16)
    chans = b"".join(n.encode() + b"\0" + struct.pack("<iBxxxii", 1, 0, 1, 1) for n in "BGR") + b"\0"
    hdr = b"v/1\x01" + struct.pack("<I", 2)
    hdr += _attr("channels", "chlist", chans)
    hdr += _attr("compression", "compression", bytes([code]))
    box = struct.pack("<4i", 0, 0, w - 1, h - 1)
    hdr += _attr("dataWindow", "box2i", box) + _attr("displayWindow", "box2i", box)
    hdr += _attr("lineOrder", "lineOrder", b"\0") + _attr("pixelAspectRatio", "float", struct.pack("<f", 1.0))
    hdr += _attr("screenWindowCenter", "v2f", struct.pack("<ff", 0, 0)) + _attr("screenWindowWidth", "float", struct.pack("<f", 1.0))
    hdr += b"\0"
    nb = -(-h // per)
    blocks = []
    for b in range(nb):
        y0 = b * per
        lines = half[y0:y0 + per]
        raw = np.stack([lines[:, :, 2], lines[:, :, 1], lines[:, :, 0]], 1).astype("<f2").tobytes()   # 줄마다 B,G,R
        if code in (2, 3):
            a = np.frombuffer(raw, np.uint8)
            t = np.concatenate([a[0::2], a[1::2]])                # 재배열: 짝수 바이트 먼저, 홀수 나중
            p = t.copy()
            p[1:] = (t[1:].astype(np.int16) - t[:-1].astype(np.int16) + 128).astype(np.uint8)   # 예측기
            comp = zlib.compress(p.tobytes(), 1)
            if len(comp) < len(raw):
                raw = comp
        blocks.append(struct.pack("<ii", y0, len(raw)) + raw)
    base = len(hdr) + 8 * nb
    offs, pos = [], base
    for blk in blocks:
        offs.append(pos)
        pos += len(blk)
    Path(path).write_bytes(hdr + struct.pack(f"<{nb}Q", *offs) + b"".join(blocks))
    return Path(path)
