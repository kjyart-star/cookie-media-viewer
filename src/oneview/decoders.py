"""mpv/ffmpeg 가 못 여는 이미지(카메라 RAW, HEIC, PSD, SVG)를 풀어 캐시 폴더에 두고 경로를 돌려준다.

라이브러리 미설치·디코드 실패는 None. 예외를 밖으로 내보내지 않는다.
"""
from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

# 무거운 라이브러리(rawpy·pillow_heif·psd_tools·tifffile·PIL)는 처음 쓸 때 불러온다(시작 시간 단축).
# 밖에서 decoders.rawpy 처럼 읽어도 되고(없으면 None), 안에서는 _lib("rawpy") 로 쓴다.
_LAZY = ("rawpy", "pillow_heif", "psd_tools", "tifffile", "Image")


def _lib(name: str):
    if name in globals():
        return globals()[name]
    try:
        if name == "Image":
            from PIL import Image as mod
        else:
            import importlib

            mod = importlib.import_module(name)
    except Exception:  # noqa: BLE001
        mod = None
    globals()[name] = mod
    return mod


def __getattr__(name):
    if name in _LAZY:
        return _lib(name)
    raise AttributeError(name)


RAW_EXT = frozenset("cr2 cr3 nef arw dng raf orf rw2 pef srw".split())
HEIC_EXT = frozenset("heic heif".split())
PSD_EXT = frozenset("psd psb".split())
SVG_EXT = frozenset(["svg"])

MAX_CACHE_BYTES = 500 * 1024 * 1024
SVG_MAX_SIDE = 8192

# libmpv 가 인스턴스마다 띄우는 내장 Lua 스크립트를 모두 끈다(뷰어·썸네일·파형 어디서도 안 쓴다).
# 윈도우의 LuaJIT 은 Lua 오류를 구조적 예외(0xe24c4a02)로 던지는데, faulthandler(pytest 가 켠다)는 그때마다
# 잠금 없이 모든 스레드의 스택을 훑다가 access violation 으로 프로세스를 죽일 수 있다.
MPV_NO_SCRIPTS = dict.fromkeys(("osc", "ytdl", "load_stats_overlay", "load_console", "load_commands",
                                "load_auto_profiles", "load_select", "load_positioning", "load_context_menu"), "no")


def _ext(path) -> str:
    return Path(path).suffix.lower().lstrip(".")


def needs_fallback(path) -> bool:
    """RAW 와 HEIC 는 항상 True(mpv 는 HEIC 를 잘못된 크기로 열 때가 있다). psd/svg 는 mpv 먼저 시도."""
    return _ext(path) in RAW_EXT or _ext(path) in HEIC_EXT


def cache_dir() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    elif os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "CookieMediaViewer"


def cache_key(path, suffix: str) -> str:
    """sha256(절대경로|수정시각(ns)|크기) 앞 24자 + 확장자(점 포함)."""
    p = Path(path)
    st = p.stat()
    raw = f"{p.resolve()}|{st.st_mtime_ns}|{st.st_size}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24] + suffix


def prune_cache(directory, limit: int = MAX_CACHE_BYTES, keep=None) -> None:
    """총합이 limit 를 넘으면 mtime 이 오래된 것부터 지운다. keep 파일은 보존."""
    try:
        d = Path(directory)
        keep_p = Path(keep).resolve() if keep else None
        files = []
        for f in d.iterdir():
            if f.is_file():
                st = f.stat()
                files.append((st.st_mtime_ns, st.st_size, f))
        total = sum(s for _, s, _ in files)
        for _, size, f in sorted(files, key=lambda t: t[0]):
            if total <= limit:
                break
            if keep_p is not None and f.resolve() == keep_p:
                continue
            try:
                f.unlink()
                total -= size
            except OSError:
                pass
    except Exception:  # noqa: BLE001
        pass


def _decode_raw(src: Path, out_tiff: Path, out_png: Path) -> Path | None:
    rawpy, tifffile, Image = _lib("rawpy"), _lib("tifffile"), _lib("Image")
    if rawpy is None:
        return None
    with rawpy.imread(str(src)) as r:
        rgb = r.postprocess(output_bps=16, use_camera_wb=True, no_auto_bright=True)
    if tifffile is not None:
        tifffile.imwrite(str(out_tiff), rgb, photometric="rgb")
        return out_tiff
    if Image is None:
        return None
    Image.fromarray((rgb >> 8).astype("uint8")).save(out_png)  # 8비트로 낮춤
    return out_png


def _decode_heic(src: Path, out: Path) -> Path | None:
    pillow_heif, Image = _lib("pillow_heif"), _lib("Image")
    if pillow_heif is None or Image is None:
        return None
    pillow_heif.register_heif_opener()
    with Image.open(src) as im:
        im.convert("RGBA" if im.has_transparency_data else "RGB").save(out)
    return out


def _decode_psd(src: Path, out: Path) -> Path | None:
    psd_tools = _lib("psd_tools")
    if psd_tools is None:
        return None
    im = psd_tools.PSDImage.open(str(src)).composite()
    if im is None:
        return None
    im.save(out)
    return out


def _decode_svg(src: Path, out: Path) -> Path | None:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    if QGuiApplication.instance() is None:
        return None
    r = QSvgRenderer(str(src))
    if not r.isValid():
        return None
    size = r.defaultSize()
    w, h = size.width(), size.height()
    if w <= 0 or h <= 0:
        w, h = 1024, 1024
    scale = min(1.0, SVG_MAX_SIDE / max(w, h))
    w, h = max(1, int(w * scale)), max(1, int(h * scale))
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    r.render(p)
    p.end()
    return out if img.save(str(out), "PNG") else None


def fallback_decode(path) -> Path | None:
    """RAW/HEIC/PSD/SVG 를 캐시 폴더의 TIFF(RAW) 또는 PNG 로 풀어 경로를 돌려준다. 실패 시 None."""
    try:
        src = Path(path)
        ext = _ext(src)
        if ext in RAW_EXT:
            kind = "raw"
        elif ext in HEIC_EXT:
            kind = "heic"
        elif ext in PSD_EXT:
            kind = "psd"
        elif ext in SVG_EXT:
            kind = "svg"
        else:
            return None
        d = cache_dir()
        d.mkdir(parents=True, exist_ok=True)
        tiff_out = d / cache_key(src, ".tif")
        png_out = d / cache_key(src, ".png")
        for hit in (tiff_out, png_out):
            if hit.is_file():
                hit.touch()  # LRU
                return hit
        if kind == "raw":
            out = _decode_raw(src, tiff_out, png_out)
        elif kind == "heic":
            out = _decode_heic(src, png_out)
        elif kind == "psd":
            out = _decode_psd(src, png_out)
        else:
            out = _decode_svg(src, png_out)
        if out is None or not out.is_file():
            return None
        prune_cache(d, MAX_CACHE_BYTES, keep=out)
        return out
    except Exception:  # noqa: BLE001
        return None
