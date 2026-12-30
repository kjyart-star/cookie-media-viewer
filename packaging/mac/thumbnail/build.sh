#!/usr/bin/env bash
# 파인더 썸네일 확장을 빌드해 <앱>/Contents/PlugIns/CMVThumbnail.appex 에 넣는다(서명은 build_mac.sh).
# 사용: build.sh <앱 경로> <버전>. ffmpeg 는 앱이 이미 묶은 Contents/Frameworks 의 dylib 을 그대로 링크한다.
set -euo pipefail
SRC=$(cd "$(dirname "$0")" && pwd)
APP=$1
VERSION=$2
FW="$APP/Contents/Frameworks"
APPEX="$APP/Contents/PlugIns/CMVThumbnail.appex"
INC=$(brew --prefix ffmpeg)/include
[ -d "$INC" ] || { echo "brew install ffmpeg"; exit 1; }

# 헤더(brew)와 묶은 dylib 의 주 버전이 같아야 한다(다르면 구조체 배치가 달라진다)
LIBS=()
MINOS=0
for name in avformat avcodec avutil swscale; do
  upper=$(echo "$name" | tr '[:lower:]' '[:upper:]')
  major=$(awk -v k="LIB${upper}_VERSION_MAJOR" '$1=="#define" && $2==k {print $3}' "$INC/lib$name"/version*.h)
  lib="$FW/lib$name.$major.dylib"
  [ -n "$major" ] && [ -f "$lib" ] \
    || { echo "실패: lib$name 헤더(주 버전 ${major:-?})와 앱에 묶은 dylib 이 다름: $(cd "$FW" && ls lib$name.* 2>/dev/null | tr '\n' ' ')"; exit 1; }
  LIBS+=("$lib")
  # 확장이 실제로 열리는 최소 macOS = 링크한 dylib 들의 최소 버전 중 가장 높은 것
  m=$(otool -l "$lib" | awk '$1=="minos"{print $2; exit}')
  MINOS=$(printf '%s\n%s\n' "$MINOS" "$m" | sort -V | tail -1)
done

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
rm -rf "$APPEX"
mkdir -p "$APPEX/Contents/MacOS"
TARGET=arm64-apple-macos$MINOS
clang -O2 -Wall -target "$TARGET" -I"$INC" -c "$SRC/decode.c" -o "$WORK/decode.o"
swiftc -O -target "$TARGET" -application-extension -parse-as-library -module-name CMVThumbnail \
  -module-cache-path "$WORK/modules" -import-objc-header "$SRC/decode.h" "$SRC/Thumbnail.swift" "$WORK/decode.o" "${LIBS[@]}" \
  -Xlinker -rpath -Xlinker @executable_path/../../../../Frameworks \
  -Xlinker -e -Xlinker _NSExtensionMain \
  -o "$APPEX/Contents/MacOS/CMVThumbnail"
sed -e "s/__VERSION__/$VERSION/g" -e "s/__MINOS__/$MINOS/g" "$SRC/Info.plist" >"$APPEX/Contents/Info.plist"
plutil -lint "$APPEX/Contents/Info.plist" >/dev/null
echo "   CMVThumbnail.appex $VERSION (macOS $MINOS 이상)"
