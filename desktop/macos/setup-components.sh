#!/bin/bash
set -euo pipefail

support=$1
case "$(/usr/bin/uname -m)" in
  arm64)
    python_arch=aarch64; ff_arch=arm64; torch=2.5.1
    python_digest=48080797d7a1e33414cf6f2304012a527b3f342f4ad386e09db4650deec9f5f2
    ffmpeg_digest=a90e3db6a3fd35f6074b013f948b1aa45b31c6375489d39e572bea3f18336584
    ffprobe_digest=bb2db6f5d8cef919da12fbf592119a987202a8c060a886f3cab091f9cab90b64
    deno_digest=09a92f9c78ae8f6215631156dd5585f038aa81f9e20d185d6f8a7dcfe925e17f ;;
  x86_64)
    python_arch=x86_64; ff_arch=x64; torch=2.2.2
    python_digest=b84fdba7b84c9fa79eccfe839374367f5767a13b19633fc6a893841f701baa62
    ffmpeg_digest=ebdddc936f61e14049a2d4b549a412b8a40deeff6540e58a9f2a2da9e6b18894
    ffprobe_digest=fa3add0ce901f7241abe0dfc0155d958fc834aca3f8ce61f87cc712ae669c1e0
    deno_digest=a9b39ef1fb1839eb3a5c37573f3967ce43be4ea0cc0592cacec7a924b2f9e6cb ;;
  *) echo "Unsupported Mac architecture"; exit 1 ;;
esac
mkdir -p "$support"
destination="$support/components-v1"
model=955717e8-8726e21a.th
if [ -f "$destination/ready" ]; then exit 0; fi
staging=$(/usr/bin/mktemp -d "$support/.components.XXXXXXXX")
trap '/bin/rm -rf -- "$staging"' EXIT
mkdir -p "$staging/payload/bin" "$staging/payload/models"

fetch() {
  local url=$1 file=$2 digest=$3
  /usr/bin/curl --fail --location --silent --show-error --retry 2 --connect-timeout 15 \
    --proto '=https' --proto-redir '=https' "$url" --output "$file"
  printf '%s  %s\n' "$digest" "$file" | /usr/bin/shasum -a 256 -c -
}
echo "Downloading private Python runtime"
fetch "https://github.com/astral-sh/python-build-standalone/releases/download/20261211/cpython-3.11.18%2B20261211-$python_arch-apple-darwin-install_only.tar.gz" "$staging/python.tgz" "$python_digest"
/usr/bin/tar -xzf "$staging/python.tgz" -C "$staging/payload"
python="$staging/payload/python/bin/python3"

echo "Downloading and verifying FFmpeg, FFprobe, yt-dlp and Deno"
ff="https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1"
bin="$staging/payload/bin"
fetch "$ff/ffmpeg-darwin-$ff_arch" "$bin/ffmpeg" "$ffmpeg_digest"
fetch "$ff/ffprobe-darwin-$ff_arch" "$bin/ffprobe" "$ffprobe_digest"
fetch "https://github.com/yt-dlp/yt-dlp/releases/download/2026.12.06/yt-dlp_macos" "$bin/yt-dlp" \
  4cc85940e10e5d7f8705d1461dba87fda6d9f703fc3ea3de978349c4492c1417
fetch "https://github.com/denoland/deno/releases/download/v2.9.9/deno-$python_arch-apple-darwin.zip" "$staging/deno.zip" "$deno_digest"
/usr/bin/unzip -q "$staging/deno.zip" deno -d "$bin"
chmod +x "$bin/"*

echo "Installing Demucs and PyTorch $torch"
"$python" -I -m pip --isolated --disable-pip-version-check install --no-cache-dir --no-compile \
  --index-url https://pypi.org/simple "torch==$torch" "torchaudio==$torch" 'demucs==4.0.1' 'numpy==1.26.4'
echo "Downloading the htdemucs model"
fetch "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/$model" "$staging/payload/models/$model" \
  8726e21a993978c7ba086d3872e7608d7d5bfca646ca4aca459ffda844faa8b4

echo "Verifying the local runtime"
"$python" -I -c 'import torch, torchaudio, demucs; assert float(torch.ones(1).sum()) == 1'
"$bin/ffmpeg" -version > /dev/null
"$bin/ffprobe" -version > /dev/null
"$bin/deno" --version > /dev/null
"$bin/yt-dlp" --version > /dev/null
touch "$staging/payload/ready"
"$python" -I -c 'from pathlib import Path; import sys; source,dest=map(Path,sys.argv[1:]); (source.rename(dest) if not dest.exists() else None)' "$staging/payload" "$destination"
[ -f "$destination/ready" ]
echo "Components ready"
