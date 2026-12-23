"""최소 EXR 읽기(캐시 변환 전용). 앱에 들어 있는 것(numpy·zlib)만 쓴다 — ffmpeg 실행 파일·OpenEXR 라이브러리가 번들에 없다.

지원: 단일 파트 스캔라인, 비압축·ZIPS·ZIP(압축 0·2·3), 채널 half/float, RGB 또는 Y(회색). 알파 채널·타일·멀티파트·PIZ/DWA/B44 등은
지원하지 않는다(probe 가 이유를 돌려주고 호출 쪽은 원본 재생으로 둔다). Qt·mpv 의존 없음.
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np

_MAGIC = 0x01312F76
NONE, RLE, ZIPS, ZIP = 0, 1, 2, 3
_LINES = {NONE: 1, RLE: 1, ZIPS: 1, ZIP: 16}
_NAMES = {0: "NONE", 1: "RLE", 2: "ZIPS", 3: "ZIP", 4: "PIZ", 5: "PXR24", 6: "B44", 7: "B44A", 8: "DWAA", 9: "DWAB"}


@dataclass
class ExrInfo:
    w: int
    h: int
    x0: int
    y0: int
    compression: int
    channels: list            # [(이름, 픽셀형식 0/1/2)] 헤더 순서(알파벳)
    data_off: int             # 오프셋 표 시작
    reason: str = ""          # 비어 있지 않으면 캐시 못 함

    @property
    def ok(self) -> bool:
        return not self.reason


def read_header(buf) -> ExrInfo:
    """buf = 파일 앞부분(헤더 + 오프셋 표 시작까지, 보통 수 KB)을 담은 bytes"""
    if len(buf) < 8 or struct.unpack_from("<I", buf, 0)[0] != _MAGIC:
        return ExrInfo(0, 0, 0, 0, 0, [], 0, "EXR 아님")
    ver = struct.unpack_from("<I", buf, 4)[0]
    i = 8
    attrs: dict[str, tuple[str, bytes]] = {}
    while i < len(buf) and buf[i] != 0:
        j = buf.index(b"\0", i)
        name = buf[i:j].decode("latin1")
        i = j + 1
        j = buf.index(b"\0", i)
        typ = buf[i:j].decode("latin1")
        i = j + 1
        (sz,) = struct.unpack_from("<i", buf, i)
        i += 4
        attrs[name] = (typ, buf[i:i + sz])
        i += sz
    i += 1
    chans = []
    if "channels" in attrs:
        cb = attrs["channels"][1]
        k = 0
        while k < len(cb) and cb[k] != 0:
            j = cb.index(b"\0", k)
            nm = cb[k:j].decode("latin1")
            ptype = struct.unpack_from("<i", cb, j + 1)[0]
            xs, ys = struct.unpack_from("<ii", cb, j + 9)
            chans.append((nm, ptype, xs, ys))
            k = j + 17
    dw = struct.unpack("<4i", attrs["dataWindow"][1]) if "dataWindow" in attrs else (0, 0, -1, -1)
    comp = attrs["compression"][1][0] if "compression" in attrs else 0
    info = ExrInfo(dw[2] - dw[0] + 1, dw[3] - dw[1] + 1, dw[0], dw[1], comp, [(c[0], c[1]) for c in chans], i)
    names = [c[0] for c in chans]
    if ver & 0x1A00:   # 0x200 타일 / 0x800 딥 / 0x1000 멀티파트
        info.reason = "타일·딥·멀티파트 EXR"
    elif comp not in _LINES:
        info.reason = f"압축 {_NAMES.get(comp, comp)} 는 캐시 변환 미지원"
    elif any(c[1] not in (1, 2) or c[2] != 1 or c[3] != 1 for c in chans):
        info.reason = "채널 형식 미지원"
    elif "A" in names:
        info.reason = "알파 채널이 있는 EXR"
    elif not ({"R", "G", "B"} <= set(names) or "Y" in names):
        info.reason = "RGB 채널 없음"
    elif "dataWindow" not in attrs or info.w <= 0 or info.h <= 0:
        info.reason = "데이터 창 없음"
    return info


def probe(path) -> ExrInfo:
    with open(path, "rb") as f:
        return read_header(f.read(65536))


def _undo_zip(a: np.ndarray) -> np.ndarray:
    """ZIP 의 예측기·재배열을 되돌린다. a: (블록 수, 블록 바이트) uint8(블록마다 따로, 제자리로 계산). 한 번의 numpy 호출로 전부."""
    a[:, 1:] += np.uint8(128)                    # t[i] = t[i-1] + t[i] - 128 (mod 256) -> 블록 안의 누적합
    np.cumsum(a, axis=1, dtype=np.uint8, out=a)
    n = a.shape[1]
    out = np.empty_like(a)
    h = (n + 1) // 2
    out[:, 0::2] = a[:, :h]
    out[:, 1::2] = a[:, h:]
    return out


def read_bits(path, info: ExrInfo | None = None) -> np.ndarray:
    """(h, w, 3) uint16 — 각 값은 half 부동소수점의 비트. float 채널은 half 로 줄인다. 실패하면 예외.
    블록마다 numpy 를 부르면 파이썬 오버헤드가 GIL 을 잡아 스레드가 늘지 않으므로, 줄 단위로 모아 한 번에 되돌린다."""
    with open(path, "rb") as f:
        data = f.read()
    info = info or read_header(data[:65536])
    if not info.ok:
        raise ValueError(info.reason)
    w, h = info.w, info.h
    per = _LINES[info.compression]
    nblocks = -(-h // per)
    offs = struct.unpack_from(f"<{nblocks}Q", data, info.data_off)
    names = [c[0] for c in info.channels]
    sizes = [2 if c[1] == 1 else 4 for c in info.channels]
    lb = sum(sizes) * w                                    # 한 줄(모든 채널)의 바이트
    nfull = h // per                                       # 꽉 찬 블록 수(마지막 부분 블록은 따로)
    full = np.empty((nfull, per * lb), np.uint8)
    packed = []                                            # 압축을 푼 블록 번호(예측기를 되돌려야 함)
    tail = None
    zipped = info.compression in (ZIP, ZIPS)
    for off in offs:
        y, sz = struct.unpack_from("<ii", data, off)
        raw = data[off + 8: off + 8 + sz]
        b = (y - info.y0) // per
        lines = min(per, h - (y - info.y0))
        need = lb * lines
        comp = zipped and len(raw) < need
        if comp:
            raw = zlib.decompress(raw)
        if len(raw) != need:
            raise ValueError("EXR 블록 크기 불일치")
        if lines == per:
            full[b] = np.frombuffer(raw, np.uint8)
            if comp:
                packed.append(b)
        else:
            t = np.frombuffer(raw, np.uint8).copy()
            if comp:
                t = _undo_zip(t.reshape(1, -1))[0]
            tail = (b, t)
    if packed:
        if len(packed) == nfull:
            full = _undo_zip(full)
        else:
            idx = np.array(packed)
            full[idx] = _undo_zip(full[idx])
    lines_arr = np.empty((h, lb), np.uint8)
    lines_arr[:nfull * per] = full.reshape(nfull * per, lb)
    if tail is not None:
        lines_arr[tail[0] * per:] = tail[1].reshape(-1, lb)
    want = ("R", "G", "B") if {"R", "G", "B"} <= set(names) else ("Y", "Y", "Y")
    out = np.empty((h, w, 3), np.uint16)
    pos = 0
    chan = {}
    for nm, (_n, pt), s in zip(names, info.channels, sizes):
        seg = lines_arr[:, pos:pos + s * w]
        pos += s * w
        if nm in want:
            if pt == 1:
                chan[nm] = np.ascontiguousarray(seg).view("<u2")
            else:
                with np.errstate(over="ignore", invalid="ignore"):
                    chan[nm] = np.ascontiguousarray(seg).view("<f4").astype(np.float16).view(np.uint16)
    for k, nm in enumerate(want):
        out[:, :, k] = chan[nm]
    return out


DISPLAY_GAMMA = 2.2   # mpv(libplacebo 0.41, libmpv FBO)가 선형(linear) EXR 을 화면용으로 바꾸는 곡선: 순수 거듭제곱 2.2 (sRGB 구간식이 아님 — 실측, tests/uicheck 의 색 비교)


def display_lut() -> np.ndarray:
    """half 비트(0..65535) -> 0..65535 화면용 인코딩 값(0~1 밖은 잘림, NaN 은 0)"""
    with np.errstate(invalid="ignore"):
        v = np.arange(65536, dtype=np.uint16).view(np.float16).astype(np.float64)
    v = np.clip(np.nan_to_num(v, nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0)
    return np.clip(np.rint(np.power(v, 1.0 / DISPLAY_GAMMA) * 65535.0), 0, 65535).astype(np.uint16)


def display_lut8() -> np.ndarray:
    """half 비트(0..65535) -> 0..255 화면용 8bit 값(감마 2.2 적용, 0~1 밖은 잘림). 4K 전체 해상도로 60fps 를 내려는 8bit 캐시용"""
    with np.errstate(invalid="ignore"):
        v = np.arange(65536, dtype=np.uint16).view(np.float16).astype(np.float64)
    v = np.clip(np.nan_to_num(v, nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0)
    return np.clip(np.rint(np.power(v, 1.0 / DISPLAY_GAMMA) * 255.0), 0, 255).astype(np.uint8)


def exceeds_one(bits: np.ndarray) -> bool:
    """1.0 을 넘는 값(하이라이트)이 있는가 — 비트 0x3C00 보다 큰 양수. 음수·NaN 제외"""
    b = bits.reshape(-1)
    return bool(((b > 0x3C00) & (b < 0x7C00)).any())


def describe(path) -> str:
    return str(Path(path).name)
