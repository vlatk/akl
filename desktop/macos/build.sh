#!/bin/bash
set -euo pipefail
export MACOSX_DEPLOYMENT_TARGET=13.0
root="$(cd "$(dirname "$0")/../.." && pwd)"
out="${1:-$root/dist/macos}"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
app="$out/Any Karaoke Locally.app"
[ ! -e "$app" ] || { echo "Choose an empty output directory."; exit 1; }
scratch=$(/usr/bin/mktemp -d "$out/.build.XXXXXXXX")
trap '/bin/rm -rf -- "$scratch"' EXIT
pkg="$scratch/Any Karaoke Locally.app/Contents"
mkdir -p "$pkg/MacOS" "$pkg/Resources/karaoke/web"
for arch in arm64 x86_64; do
  /usr/bin/xcrun swiftc -O -target "$arch-apple-macos13.0" -framework AppKit -framework WebKit \
    "$root/desktop/macos/AKL.swift" -o "$scratch/AKL-$arch"
done
/usr/bin/lipo -create "$scratch/AKL-arm64" "$scratch/AKL-x86_64" -output "$pkg/MacOS/AKL"
cp "$root/desktop/macos/Info.plist" "$pkg/Info.plist"
cp "$root/desktop/macos/setup-components.sh" "$pkg/Resources/"
cp "$root/karaoke/"*.py "$pkg/Resources/karaoke/"
for pattern in css html jpg js lrc wav; do cp "$root/karaoke/web/"*."$pattern" "$pkg/Resources/karaoke/web/"; done
if [ -f "$root/karaoke/web/Satoshi-Bold.otf" ]; then cp "$root/karaoke/web/Satoshi-Bold.otf" "$pkg/Resources/karaoke/web/"; fi
cp "$root/LICENSE" "$pkg/Resources/LICENSE"
mkdir -p "$scratch/AKL.iconset"
cp "$root/desktop/macos/icon.png" "$scratch/icon.png"
for size in 16 32 128 256 512; do
  /usr/bin/sips -z "$size" "$size" "$scratch/icon.png" --out "$scratch/AKL.iconset/icon_"$size"x"$size".png" >/dev/null
  double=$((size*2))
  /usr/bin/sips -z "$double" "$double" "$scratch/icon.png" --out "$scratch/AKL.iconset/icon_"$size"x"$size"@2x.png" >/dev/null
done
/usr/bin/iconutil -c icns "$scratch/AKL.iconset" -o "$pkg/Resources/AKL.icns"
/usr/bin/codesign --force --sign "${AKL_CODESIGN_IDENTITY:--}" "$scratch/Any Karaoke Locally.app"
mv "$scratch/Any Karaoke Locally.app" "$app"
cp "$root/Uninstall-Mac.command" "$out/"
chmod +x "$out/Uninstall-Mac.command"
/usr/bin/ditto -c -k --sequesterRsrc --keepParent "$app" "$out/AKL-macOS-universal.zip"
