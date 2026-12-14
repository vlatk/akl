"""Install the optional YouTube tools into this app's bin folder."""
from hashlib import sha256
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile
import platform
import re
import sys

from karaoke.media import missing_tools, program, youtube_runtime

BIN = Path(__file__).resolve().parents[1] / "bin"
YTDLP = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/"
FFMPEG = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
CHUNK = 1024 * 1024


def read_text(url):
    with urlopen(url, timeout=30) as reply:
        return reply.read(128 * 1024).decode("utf-8")


def download(url, destination, expected):
    digest = sha256()
    if not re.fullmatch(r"[a-fA-F0-9]{64}", expected):
        raise ValueError(f"No valid published checksum for {destination.name}.")
    with urlopen(url, timeout=30) as reply, destination.open("wb") as stream:
        while block := reply.read(CHUNK):
            digest.update(block)
            stream.write(block)
    if digest.hexdigest().lower() != expected.lower():
        raise ValueError(f"Checksum verification failed for {destination.name}. Try setup again later.")


def install_yt(staging, destination=None):
    destination = BIN if destination is None else destination
    match = re.search(r"^([a-fA-F0-9]{64})[ \t]+\*?yt-dlp\.exe[ \t]*\r?$",
                      read_text(YTDLP + "SHA2-256SUMS"), re.MULTILINE)
    if not match:
        raise ValueError("The published yt-dlp checksum list does not contain yt-dlp.exe.")
    path = staging / "yt-dlp.exe"
    download(YTDLP + path.name, path, match[1])
    path.replace(destination / path.name)


def install_ffmpeg(staging, destination=None):
    destination = BIN if destination is None else destination
    print("Downloading FFmpeg Essentials (about 115 MB)…", flush=True)
    package = staging / "ffmpeg.zip"
    checksum = read_text(FFMPEG + ".sha256").split()[0]
    download(FFMPEG, package, checksum)
    names = ("ffmpeg.exe", "ffprobe.exe")
    with ZipFile(package) as archive:
        for name in names:
            members = [item for item in archive.namelist() if item.endswith("/bin/" + name)]
            if len(members) != 1:
                raise ValueError(f"The FFmpeg archive did not contain exactly one {name}.")
            with archive.open(members[0]) as source, (staging / name).open("wb") as target:
                copyfileobj(source, target, CHUNK)
        notices = [name for name in archive.namelist() if name.endswith(("/LICENSE", "/LICENSE.txt", "/README.txt"))]
        for name in notices:
            target = destination / ("ffmpeg-" + Path(name).name)
            with archive.open(name) as source, target.open("wb") as stream:
                copyfileobj(source, stream, CHUNK)
    for name in names:
        (staging / name).replace(destination / name)


def main():
    if platform.system() != "Windows" or platform.machine().lower() not in ("amd64", "x86_64"):
        raise ValueError("This setup downloads Windows x64 binaries.")
    BIN.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=BIN) as temp:
        staging = Path(temp)
        if "--update" in sys.argv or not program("yt-dlp"):
            print("Downloading yt-dlp…", flush=True)
            install_yt(staging)
        if "--update" in sys.argv or missing_tools("ffmpeg", "ffprobe"):
            install_ffmpeg(staging)
    print("Detected: yt-dlp, FFmpeg and FFprobe. Reopen Add song in RRM Karaoke.")
    if not youtube_runtime():
        print("For full YouTube support install current Node.js LTS or Deno, then restart RRM Karaoke.")
        print("Node.js: https://nodejs.org/en/download")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, IndexError) as error:
        print(f"Setup could not finish: {error}", file=sys.stderr)
        sys.exit(1)
