#!/bin/bash
set -euo pipefail

if /usr/bin/pgrep -x AKL >/dev/null; then
  echo "Quit AKL before uninstalling."; exit 1
fi
id=com.vlatk.akl
app_name="Any Karaoke Locally.app"
here="$(cd "$(dirname "$0")" && pwd -P)"
apps=( "/Applications/$app_name" "$HOME/Applications/$app_name" "$here/$app_name" )
if [ "$#" -gt 0 ]; then apps+=( "$1" ); fi
targets=(
  "$HOME/Library/Application Support/Any Karaoke Locally"
  "$HOME/Library/Caches/$id"
  "$HOME/Library/WebKit/$id"
  "$HOME/Library/HTTPStorages/$id"
  "$HOME/Library/HTTPStorages/$id.binarycookies"
  "$HOME/Library/Preferences/$id.plist"
  "$HOME/Library/Saved Application State/$id.savedState"
)
for app in "${apps[@]}"; do
  [ -d "$app" ] || continue
  [ ! -L "$app" ] || continue
  if [ "$(/usr/libexec/PlistBuddy -c 'Print CFBundleIdentifier' "$app/Contents/Info.plist" 2>/dev/null)" = "$id" ]; then
    targets+=( "$app" )
  fi
done
printf 'AKL will remove these files if present, including downloaded tracks, packs and settings:\n'
printf '  %s\n' "${targets[@]}"
read -r -p 'Type DELETE AKL to confirm: ' answer
[ "$answer" = 'DELETE AKL' ] || exit 0
for target in "${targets[@]}"; do
  if [ -e "$target" ] || [ -L "$target" ]; then /bin/rm -rf -- "$target"; fi
done
echo "AKL and its local data were removed."
