"""Small, optional artwork cache. Playback never depends on a provider."""
import json
import re
import subprocess
import time
from http.client import HTTPException
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .media import VIDEO_ID, match_text, program

MAX_IMAGE = 8 * 1024**2
MAX_COVER = 512 * 1024
_lock = Lock()
_mb_lock = Lock()
_last_request = 0.0


def allowed(url):
    address = urlsplit(url)
    host = address.hostname or ""
    return (address.scheme == "https" and address.netloc == host and
            (host in ("i.ytimg.com", "musicbrainz.org", "coverartarchive.org", "archive.org")
             or host.endswith(".archive.org") or host.endswith(".mzstatic.com")))


class Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl):
            raise ValueError("Unexpected artwork redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, limit=MAX_IMAGE):
    if not allowed(url):
        raise ValueError("Unknown artwork provider")
    request = Request(url, headers={"User-Agent": "RRM-Karaoke/0.1 (Windows desktop; album artwork)"})
    with build_opener(Redirect()).open(request, timeout=4) as response:
        payload = response.read(limit+1)
    if len(payload) > limit:
        raise ValueError("Artwork response too large")
    return payload


def local_tags(path):
    """Prefer a tagged artist and song over filenames such as 001.mp3."""
    probe = program("ffprobe")
    if not probe:
        return {}
    try:
        output = subprocess.run(
            [probe, "-v", "error", "-protocol_whitelist", "file",
             "-format_whitelist", "mov,mp3,wav,flac,ogg,matroska,aac",
             "-show_entries", "format=duration:format_tags=title,artist,album_artist", "-of", "json", str(path)],
            capture_output=True, timeout=4, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        info = json.loads(output.stdout)["format"]
        tags = {k.lower(): v.strip()[:250] for k, v in info.get("tags", {}).items()}
        artist = tags.get("artist") or tags.get("album_artist")
        result = {}
        if artist and tags.get("title"):
            result.update(artist=artist, title=tags["title"])
        if info.get("duration"):
            duration = float(info["duration"])
            if 0 < duration <= 900:
                result["duration"] = duration
        return result
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return {}


def release_images(title, artist):
    global _last_request
    def clean(value):
        return " ".join(re.findall(r"\w+", value))[:180]
    if not title or not artist:
        return
    query = f'recording:"{clean(title)}" AND artist:"{clean(artist)}"'
    params = urlencode(dict(query=query, fmt="json", limit=5))
    with _mb_lock:
        time.sleep(max(0, _last_request + 1.05 - time.monotonic()))
        _last_request = time.monotonic()
        result = json.loads(download("https://musicbrainz.org/ws/2/recording/?" + params, 1024**2))
    ids = []
    for item in result.get("recordings", []):
        if match_text(item.get("title", "")) != match_text(title):
            continue
        credits = [c.get("name") or c.get("artist", {}).get("name", "") for c in item.get("artist-credit", [])]
        if match_text(artist) not in [match_text(value) for value in credits + [" ".join(credits)]]:
            continue
        for release in item.get("releases", []):
            rid = release.get("id", "")
            if re.fullmatch(r"[a-f0-9-]{36}", rid) and rid not in ids:
                ids.append(rid)
    for rid in ids[:3]:
        yield f"https://coverartarchive.org/release/{rid}/front-500"


def square(data):
    """Decode only a still image, crop center and store a uniform bounded JPEG."""
    if not (data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")) or
            data.startswith(b"RIFF") and data[8:12] == b"WEBP"):
        raise ValueError("Выберите изображение JPG, PNG или WebP.")
    tool = program("ffmpeg")
    if not tool:
        raise ValueError("Для обработки обложки нужен FFmpeg.")
    try:
        result = subprocess.run(
            [tool, "-v", "error", "-max_alloc", "100000000", "-threads", "1",
             "-protocol_whitelist", "pipe", "-f", "image2pipe", "-i", "pipe:0",
             "-frames:v", "1", "-vf", "crop=min(iw\\,ih):min(iw\\,ih),scale=500:500,setsar=1",
             "-c:v", "mjpeg", "-q:v", "3", "-f", "image2pipe", "pipe:1"],
            input=data, capture_output=True, timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)
    except subprocess.SubprocessError as exc:
        raise ValueError("Не удалось прочитать обложку.") from exc
    if not result.stdout.startswith(b"\xff\xd8") or len(result.stdout) > MAX_COVER:
        raise ValueError("Не удалось обработать изображение.")
    return result.stdout


def cover_info(folder):
    cover = folder / "cover.jpg"
    try:
        stamp = cover.stat().st_mtime_ns
    except FileNotFoundError:
        return {}
    return {"cover": f"/media/{folder.name}/cover.jpg?v={stamp}"}


def store(folder, jpeg, expected=None):
    with _lock:
        if expected is not None and cover_info(folder) != expected:
            return cover_info(folder)  # a later manual selection wins over a slow lookup
        with NamedTemporaryFile(dir=folder, delete=False) as handle:
            staged = Path(handle.name)
            handle.write(jpeg)
        try:
            staged.replace(folder / "cover.jpg")
        finally:
            staged.unlink(missing_ok=True)
        return cover_info(folder)


def find_cover(folder, info, source="auto"):
    before = cover_info(folder)
    if source == "auto" and before:
        return before
    video = info.get("video") or (folder.name[3:] if folder.name.startswith("yt-") else "")
    def urls():
        if source != "album" and VIDEO_ID.fullmatch(video):
            for size in ("maxresdefault", "hqdefault"):
                yield f"https://i.ytimg.com/vi/{video}/{size}.jpg"
        if source != "youtube":
            yield from release_images(info.get("title"), info.get("artist"))
    try:
        for url in urls():
            try:
                return store(folder, square(download(url)), before)
            except (OSError, ValueError, HTTPException):
                continue
    except (OSError, ValueError, HTTPException, AttributeError, TypeError):
        pass
    return {}
