#!/usr/bin/env bash
# OneView 맥(arm64) 빌드: PyInstaller .app -> libmpv·의존 dylib 묶기 -> ad-hoc 서명 -> .dmg
# 사용: scripts/build_mac.sh   (저장소 어디서든) / 필요: uv, brew install mpv dylibbundler
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$PWD
VERSION=$(python3 -c 'import tomllib;print(tomllib.load(open("pyproject.toml","rb"))["project"]["version"])')
ARCH=$(uname -m); [ "$ARCH" = "arm64" ] || { echo "arm64 맥에서만 빌드합니다 ($ARCH)"; exit 1; }
APP=dist/OneView.app
DMG=dist/OneView-$VERSION-arm64.dmg
command -v dylibbundler >/dev/null || { echo "brew install dylibbundler"; exit 1; }
LIBMPV=$(brew --prefix mpv)/lib/libmpv.2.dylib
[ -f "$LIBMPV" ] || { echo "brew install mpv"; exit 1; }

rm -rf build/pyi build/dmg dist/OneView dist/OneView.app dist/OneView-*-arm64.dmg
echo "== 아이콘"
uv run python packaging/make_icons.py mac build/icons
echo "== PyInstaller"
uv run --with pyinstaller pyinstaller --noconfirm --distpath dist --workpath build/pyi packaging/oneview.spec
rm -rf dist/OneView   # COLLECT 중간 산출물(.app 안에 이미 들어 있음)

echo "== libmpv 묶기"
FW=$APP/Contents/Frameworks
rm -rf build/mpvlibs; mkdir -p build/mpvlibs/deps
cp "$LIBMPV" build/mpvlibs/libmpv.2.dylib
chmod u+w build/mpvlibs/libmpv.2.dylib
# libmpv 가 쓰는 Homebrew dylib 전부를 deps 로 복사하고 참조를 @loader_path/ 로 바꾼다
dylibbundler -b -cd -x build/mpvlibs/libmpv.2.dylib -d build/mpvlibs/deps -p @loader_path/ >build/mpvlibs/log.txt 2>&1 \
  || { tail -20 build/mpvlibs/log.txt; exit 1; }
install_name_tool -id @loader_path/libmpv.2.dylib build/mpvlibs/libmpv.2.dylib 2>/dev/null
# dylibbundler 가 같은 LC_RPATH(@loader_path/)를 중복으로 넣으면 dlopen 이 거부한다 -> 참조가 전부 @loader_path/ 라 rpath 는 전부 제거
for f in build/mpvlibs/libmpv.2.dylib build/mpvlibs/deps/*; do
  while otool -l "$f" | awk '/LC_RPATH/{r=1} r&&/path /{print $2; r=0}' | head -1 | read -r _; do
    install_name_tool -delete_rpath @loader_path/ "$f" 2>/dev/null || break
  done
done
cp build/mpvlibs/libmpv.2.dylib build/mpvlibs/deps/* "$FW/"
echo "   묶은 dylib: libmpv + 의존 $(ls build/mpvlibs/deps | wc -l | tr -d ' ')개"

echo "== /opt/homebrew 참조 검사"
BAD=0
while IFS= read -r -u 3 f; do
  case "$(file "$f")" in *Mach-O*)
    case "$(otool -L "$f" 2>&1)" in *"/opt/homebrew"*) echo "   참조 남음: $f"; BAD=1 ;; esac ;;
  esac
done 3< <(find "$APP" -type f)
[ $BAD -eq 0 ] || { echo "실패: /opt/homebrew 참조가 남아 있음"; exit 1; }
echo "   /opt/homebrew 참조 0개"

echo "== ad-hoc 서명"
codesign --force --deep -s - "$APP"
codesign --verify --deep --strict "$APP"

echo "== dmg"
mkdir -p build/dmg
cp -R "$APP" build/dmg/
ln -s /Applications build/dmg/Applications
hdiutil create -volname "OneView $VERSION" -srcfolder build/dmg -ov -format UDZO "$DMG" >/dev/null
echo "완료: $DMG ($(du -h "$DMG" | cut -f1)), $APP ($(du -sh "$APP" | cut -f1))"
