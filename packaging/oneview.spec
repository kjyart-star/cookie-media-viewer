# PyInstaller spec — 맥(.app)·윈도우(onedir) 공용. 실행: pyinstaller packaging/oneview.spec (저장소 루트에서)
import sys
import tomllib
from pathlib import Path

ROOT = Path(SPECPATH).parent
sys.path.insert(0, str(ROOT / "src"))
import certifi  # noqa: E402
from oneview.media import AUDIO_EXT, IMAGE_EXT, MODEL_EXT, VIDEO_EXT  # noqa: E402

VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
ICONS = ROOT / "build" / "icons"
IS_MAC = sys.platform == "darwin"
ICON = ICONS / ("CookieMediaViewer.icns" if IS_MAC else "CookieMediaViewer.ico")

# 쓰지 않는 Qt 모듈(용량 절감)
EXCLUDES = [
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick", "PySide6.QtWebChannel",
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtQuick3D", "PySide6.Qt3DCore",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtDesigner", "PySide6.QtHelp",
    "PySide6.QtNetwork", "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtBluetooth", "PySide6.QtPositioning",
    "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtWebSockets", "PySide6.QtRemoteObjects",
    "PySide6.QtSpatialAudio", "PySide6.QtTextToSpeech", "PySide6.QtVirtualKeyboard", "PySide6.QtGraphs",
    "tkinter", "pytest",
]

# 윈도우: 워크플로가 받아 둔 libmpv DLL 을 앱 폴더에 넣는다(rthook_libmpv.py 가 PATH 에 올린다)
_dll = ROOT / "build" / "libmpv" / "libmpv-2.dll"
BINARIES = [(str(_dll), ".")] if (not IS_MAC and _dll.exists()) else []

# 자막 번역기(llama-server, scripts/fetch_llama.py 가 받아 둔 것). 맥은 PyInstaller 가 dylib 참조를 고치지 않게
# build_mac.sh 가 빌드 뒤에 Contents/Resources/llama 로 복사한다. 윈도우는 llama 폴더에 VC 런타임까지 넣는다.
_llama = ROOT / "build" / "llama"
if not IS_MAC and _llama.exists():
    import PySide6  # noqa: E402

    BINARIES += [(str(f), "llama") for f in sorted(_llama.iterdir())]
    BINARIES += [(str(f), "llama") for f in (Path(PySide6.__file__).parent / n for n in
                 ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll")) if f.exists()]

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT / "src")],
    binaries=BINARIES,
    datas=[(certifi.where(), "certifi"), (str(ROOT / "src" / "oneview" / "assets"), "oneview/assets")]
    # Blender 가 파일로 읽어 실행하는 것들(묶음 속 바이트코드로는 안 된다)
    + [(str(ROOT / "src" / "oneview" / "model3d" / n), "oneview/model3d") for n in ("scene.py", "wire.py", "blender_dump.py")]
    + [(str(ROOT / "docs" / "third-party.md"), "."), (str(ROOT / "docs" / "licenses" / "Apache-2.0.txt"), "licenses"),
       (str(ROOT / "docs" / "licenses" / "llama.cpp-MIT.txt"), "licenses")],
    hiddenimports=["PySide6.QtSvg", "PySide6.QtOpenGLWidgets", "OpenGL.platform.darwin", "OpenGL.platform.win32",
                   "oneview.qa", "oneview.updater", "oneview.migrate"],
    runtime_hooks=[str(ROOT / "packaging" / "rthook_libmpv.py")],
    excludes=EXCLUDES,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="CookieMediaViewer",
    console=False,
    icon=str(ICON) if ICON.exists() else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="CookieMediaViewer")

if IS_MAC:
    _types = []
    for label, exts, role in (("영상", VIDEO_EXT, "Viewer"), ("이미지", IMAGE_EXT, "Viewer"), ("오디오", AUDIO_EXT, "Viewer"), ("3D", MODEL_EXT, "Viewer")):
        _types.append({
            "CFBundleTypeName": f"쿠키미디어 뷰어 {label}",
            "CFBundleTypeRole": role,
            "LSHandlerRank": "Alternate",
            "CFBundleTypeExtensions": sorted(exts),
        })
    app = BUNDLE(
        coll,
        name="쿠키미디어 뷰어.app",
        icon=str(ICON) if ICON.exists() else None,
        bundle_identifier="com.appleseed.cookiemediaviewer",
        version=VERSION,
        info_plist={
            "CFBundleName": "쿠키미디어 뷰어",
            "CFBundleDisplayName": "쿠키미디어 뷰어",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            # 번들이 지원하는 언어 선언: 없으면 맥이 번들 안에서 시스템 언어를 en 으로 돌려준다
            "CFBundleDevelopmentRegion": "ko",
            "CFBundleLocalizations": ["ko", "en", "ja", "zh-Hans", "zh-Hant"],
            "CFBundleAllowMixedLocalizations": True,
            "LSMinimumSystemVersion": "12.0",
            "NSHighResolutionCapable": True,
            "NSPrincipalClass": "NSApplication",
            "CFBundleDocumentTypes": _types,
            # 시스템에 없는 영상 형식: 파인더 썸네일 확장(packaging/mac/thumbnail)이 받을 수 있게 알려 둔다
            "UTImportedTypeDeclarations": [
                {
                    "UTTypeIdentifier": uti,
                    "UTTypeDescription": label,
                    "UTTypeConformsTo": ["public.movie"],
                    "UTTypeTagSpecification": {"public.filename-extension": [ext], "public.mime-type": [mime]},
                }
                for uti, label, ext, mime in (
                    ("org.matroska.mkv", "Matroska Video", "mkv", "video/x-matroska"),
                    ("org.webmproject.webm", "WebM Video", "webm", "video/webm"),
                )
            ],
        },
    )
