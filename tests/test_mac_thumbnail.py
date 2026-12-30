"""파인더 썸네일 확장(packaging/mac/thumbnail): plist·빌드 순서 검사와 디코더 시험. 맥에서만 돈다.
디코더 시험은 Homebrew ffmpeg 로 decode.c 를 작은 dylib 으로 만들어 부른다(Finder·LaunchServices 는 건드리지 않는다)."""
import ctypes
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="맥 전용")

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "packaging" / "mac" / "thumbnail"


def test_extension_plist():
    info = plistlib.loads((SRC / "Info.plist").read_bytes())
    assert info["CFBundleShortVersionString"] == "__VERSION__" and info["LSMinimumSystemVersion"] == "__MINOS__"
    ext = info["NSExtension"]
    assert ext["NSExtensionPointIdentifier"] == "com.apple.quicklook.thumbnail"
    assert f'@objc({ext["NSExtensionPrincipalClass"]})' in (SRC / "Thumbnail.swift").read_text(encoding="utf-8")
    types = ext["NSExtensionAttributes"]["QLSupportedContentTypes"]
    assert {"org.matroska.mkv", "io.iina.mkv", "org.webmproject.webm", "public.avi", "com.adobe.flash.video"} <= set(types)
    # 시스템이 스스로 만드는 형식은 건드리지 않는다
    assert not {"public.mpeg-4", "com.apple.quicktime-movie", "public.movie", "public.audiovisual-content"} & set(types)
    assert plistlib.loads((SRC / "thumbnail.entitlements").read_bytes()) == {"com.apple.security.app-sandbox": True}


def test_app_declares_types():
    spec = (ROOT / "packaging" / "oneview.spec").read_text(encoding="utf-8")
    assert "UTImportedTypeDeclarations" in spec and "org.matroska.mkv" in spec and "org.webmproject.webm" in spec


def test_build_scripts():
    build = (ROOT / "scripts" / "build_mac.sh").read_text(encoding="utf-8")
    order = ['packaging/mac/thumbnail/build.sh "$APP" "$VERSION"', 'codesign --force --deep -s - "$APP"',
             'codesign --force -s - --entitlements "$APPEX_ENT" "$APPEX"', 'codesign --force -s - "$APP"',
             'codesign --verify --deep --strict "$APP"', "codesign -d --entitlements"]
    at = [build.index(line) for line in order]
    assert at == sorted(at)
    ext = (SRC / "build.sh").read_text(encoding="utf-8")
    assert "VERSION_MAJOR" in ext and "-application-extension" in ext
    # ffmpeg 는 앱에 묶인 것을 그대로 쓴다(복사하지 않는다)
    assert 'FW="$APP/Contents/Frameworks"' in ext
    assert not [line for line in ext.splitlines() if line.strip().startswith(("cp ", "ditto "))]
    subprocess.run(["bash", "-n", str(SRC / "build.sh")], check=True)


# ---------------------------------------------------------------- 디코더
@pytest.fixture(scope="module")
def decoder(tmp_path_factory):
    if not (shutil.which("clang") and shutil.which("ffmpeg") and shutil.which("brew")):
        pytest.skip("clang·ffmpeg(brew) 필요")
    prefix = subprocess.run(["brew", "--prefix", "ffmpeg"], capture_output=True, text=True).stdout.strip()
    if not (Path(prefix) / "include").is_dir():
        pytest.skip("ffmpeg 헤더 없음")
    lib = tmp_path_factory.mktemp("thumb") / "decode.dylib"
    subprocess.run(["clang", "-dynamiclib", "-O2", "-Wall", "-Werror", f"-I{prefix}/include", str(SRC / "decode.c"),
                    f"-L{prefix}/lib", "-lavformat", "-lavcodec", "-lavutil", "-lswscale", "-o", str(lib)], check=True)
    dll = ctypes.CDLL(str(lib))
    libc = ctypes.CDLL(None)
    libc.free.argtypes = [ctypes.c_void_p]

    def run(path, side=256):
        px, w, h = ctypes.c_void_p(), ctypes.c_int(), ctypes.c_int()
        err = ctypes.create_string_buffer(128)
        rc = dll.cmv_thumbnail(str(path).encode(), side, side, ctypes.c_double(5.0),
                               ctypes.byref(px), ctypes.byref(w), ctypes.byref(h), err, 128)
        if rc != 0:
            return None
        data = ctypes.string_at(px, w.value * h.value * 4)
        libc.free(px)
        return w.value, h.value, data

    return run


def make(path, *args):
    r = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *args, str(path)], capture_output=True)
    if r.returncode != 0:
        pytest.skip(f"ffmpeg 로 시험 파일을 만들 수 없음: {r.stderr[-200:]!r}")
    return path


def source(size, seconds=2):
    return ("-f", "lavfi", "-i", f"testsrc2=s={size}:r=10:d={seconds}")


def test_decode_size_and_shape(decoder, tmp_path):
    wide = make(tmp_path / "한글 이름 #1.mkv", *source("640x360"), "-c:v", "mpeg4")
    assert decoder(wide)[:2] == (256, 144)
    assert decoder(wide, 2000)[:2] == (640, 360)               # 키우지 않는다
    turned = make(tmp_path / "turned.mkv", "-display_rotation", "90", "-i", str(wide), "-c", "copy")
    assert decoder(turned)[:2] == (144, 256)
    sar = make(tmp_path / "sar.mkv", *source("200x200"), "-vf", "setsar=2", "-c:v", "mpeg4")
    assert decoder(sar)[:2] == (200, 100)


def test_decode_skips_black_start(decoder, tmp_path):
    path = make(tmp_path / "black.mkv", "-f", "lavfi", "-i", "color=black:s=320x180:r=10:d=3", *source("320x180", 7),
                "-filter_complex", "concat", "-c:v", "mpeg4", "-g", "600")
    data = decoder(path)[2]
    assert sum(data[::4]) / (len(data) / 4) > 40


def test_decode_failures(decoder, tmp_path):
    good = make(tmp_path / "good.mkv", *source("320x180"), "-c:v", "mpeg4")
    (tmp_path / "zero.mkv").write_bytes(b"")
    (tmp_path / "garbage.avi").write_bytes(bytes(range(256)) * 400)
    (tmp_path / "head.mkv").write_bytes(good.read_bytes()[:300])
    (tmp_path / "list.mkv").write_text(f"ffconcat version 1.0\nfile {good}\n", encoding="utf-8")
    (tmp_path / "net.mkv").write_text("#EXTM3U\n#EXTINF:5,\nhttp://127.0.0.1:9/x.ts\n#EXT-X-ENDLIST\n", encoding="utf-8")
    make(tmp_path / "sound.mkv", "-f", "lavfi", "-i", "sine=d=1", "-c:a", "aac")
    for name in ("zero.mkv", "garbage.avi", "head.mkv", "list.mkv", "net.mkv", "sound.mkv", "missing.mkv"):
        assert decoder(tmp_path / name) is None, name
    (tmp_path / "half.mkv").write_bytes(good.read_bytes()[: good.stat().st_size // 2])
    assert decoder(tmp_path / "half.mkv") is not None
