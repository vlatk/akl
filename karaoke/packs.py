"""Build, validate, and import portable RRM song packs."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile, ZIP_STORED
import json
import math
from urllib.parse import urlsplit
import re
import subprocess

from .media import (Cancelled, browser_args, MEDIA, fetch_audio, fetch_lyrics, process, program,
                    saved_track_labels, separate, youtube_id, youtube_runtime)
from .covers import MAX_COVER, find_cover

SCHEMA = "rrm-karaoke-pack/1"
ART_SCHEMA = "rrm-karaoke-pack/2"
MAX_SONGS = 100
MAX_PACK = 12 * 1024**3
KEY = r"(?:yt-[A-Za-z0-9_-]{11}|file-[a-f0-9]{64})"
STEMS = ("instrumental.mp3", "vocals.mp3", "video.mp4", "lyrics.lrc")
ORIGINALS = {f"original{suffix}" for suffix in MEDIA}
LYRICS_LIMIT = 1024 * 1024


def check_song(job, folder, original, clip=None):
    """Validate the actual payload before publishing either a ZIP or a catalog entry."""
    lyrics = folder / "lyrics.lrc"
    if not 0 < lyrics.stat().st_size <= LYRICS_LIMIT or not re.search(
            r"(?m)^\s*\[\d{1,3}:[0-5]\d(?:[.,:]\d{1,3})?\][^\r\n]*\S",
            lyrics.read_text(encoding="utf-8-sig")):
        raise ValueError("Missing or invalid timed lyrics.")
    probe = program("ffprobe")
    durations = []
    for name in (original, "instrumental.mp3", "vocals.mp3", "video.mp4"):
        job.check()
        path = clip if clip and name == "video.mp4" else folder / name
        video = name == "video.mp4"
        with path.open("rb") as stream:
            header = stream.read(12)
        if len(header) < 12 or (video and header[4:8] != b"ftyp"):
            raise ValueError(f"Invalid media header in {name}.")
        if not probe:
            continue
        try:
            result = subprocess.run(
                [probe, "-v", "error", "-protocol_whitelist", "file",
                 "-format_whitelist", "mov,mp3,wav,flac,ogg,matroska,aac",
                 "-select_streams", "v:0" if video else "a:0", "-show_entries",
                 "stream=codec_name:format=duration", "-of", "json", str(path)],
                capture_output=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)
            info = json.loads(result.stdout)
            codec = info["streams"][0]["codec_name"]
            duration = float(info["format"]["duration"])
            if not math.isfinite(duration) or duration <= 0 or codec == "unknown":
                raise ValueError()
        except (subprocess.SubprocessError, KeyError, IndexError, TypeError, ValueError) as error:
            raise ValueError(f"Unreadable media stream in {name}.") from error
        if not video:
            durations.append(duration)
    if durations and max(durations) - min(durations) > .25:
        raise ValueError("Original and stem durations differ by more than 250 ms.")


def progress(job, index, total, title):
    job.context = {"song": index, "total": total, "songTitle": title}


def read_info(folder):
    return saved_track_labels(json.loads((folder / "track.json").read_text(encoding="utf-8")))


def metadata(info):
    result = {key: str(info.get(key) or "")[:250] for key in ("title", "artist", "raw_title")}
    offset = info.get("lyricOffset")
    if type(offset) in (float, int) and -30 <= offset <= 30:
        result["lyricOffset"] = offset
    duration = info.get("duration")
    if type(duration) in (float, int) and 1 <= duration <= 900:
        result["duration"] = duration
    return result | {"labels_cleaned": True}


def clip_source(url):
    """Canonical single-video URLs only. Do not forward arbitrary hosts or queries."""
    parsed = urlsplit(url.strip())
    if parsed.scheme == "https":
        if parsed.netloc in ("vimeo.com", "www.vimeo.com", "player.vimeo.com"):
            match = re.fullmatch(r"/(?:video/)?([0-9]{1,14})/?", parsed.path)
            if match:
                return "https://vimeo.com/" + match[1]
        if parsed.netloc in ("www.dailymotion.com", "dailymotion.com", "dai.ly"):
            match = re.fullmatch(r"/(?:video/)?(x[a-zA-Z0-9]{2,16})(?:_[^/]*)?/?", parsed.path)
            if match:
                return "https://www.dailymotion.com/video/" + match[1]
        try:
            return "https://www.youtube.com/watch?v=" + youtube_id(url)
        except ValueError:
            pass
    raise ValueError("Нужна HTTPS-ссылка на один публичный ролик YouTube, Vimeo или Dailymotion.")


def save_clip(job, root, key, source, replace):
    target = root / key / "video.mp4"
    if target.exists() and not replace:
        raise ValueError("У песни уже есть клип. Откройте песню заново для замены.")
    fetch_video(job, root, source, target, replace=replace)
    return {"url": f"/media/{key}/video.mp4?v={target.stat().st_mtime_ns}"}


def fetch_video(job, root, video_id, destination, replace=False):
    url = clip_source(video_id if "://" in video_id else f"https://www.youtube.com/watch?v={video_id}")
    ffmpeg, downloader, probe = program("ffmpeg"), program("yt-dlp"), program("ffprobe")
    if not ffmpeg or not downloader or not probe:
        raise ValueError("Install yt-dlp, FFmpeg and FFprobe for clip downloads.")
    with TemporaryDirectory(dir=root) as temp:
        staging = Path(temp)
        process(job, [downloader, "--ignore-config", "--no-playlist", "--no-cache-dir",
                      "--max-filesize", "500M", "--match-filters", "duration <= 900 & !is_live",
                      "--socket-timeout", "15", "--retries", "2", "--newline",
                      "--ffmpeg-location", ffmpeg,
                      "-f", "b[ext=mp4][vcodec^=avc1][height<=720]/bv[height<=720]+ba/b[height<=720]",
                      "-o", str(staging / "source.%(ext)s"), *youtube_runtime(), *(browser_args(root) if url.startswith("https://www.youtube.com/") else []), "--",
                      url], staging, "Скачивание клипа", seconds=1200)
        video = next((file for file in staging.glob("source.*") if file.suffix in (".mp4", ".webm", ".mkv")), None)
        if not video or video.stat().st_size > 500 * 1024**2:
            raise RuntimeError("The downloader did not save a video.")
        codec_file = staging / "codec.txt"
        with codec_file.open("wb") as handle:
            process(job, [probe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name",
                          "-of", "default=noprint_wrappers=1:nokey=1", str(video)], staging,
                    "Checking video format", seconds=30, output=handle)
        codec = codec_file.read_text().strip()
        encode = ["-c:v", "copy"] if codec == "h264" else ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p"]
        clean = staging / "clip.mp4"
        process(job, [ffmpeg, "-nostdin", "-v", "error", "-i", str(video),
                      "-map", "0:v:0", "-map", "0:a:0?", *encode, "-c:a", "aac", "-b:a", "160k",
                      "-movflags", "+faststart", str(clean)], staging, "Подготовка видео")
        if not clean.is_file() or not clean.stat().st_size:
            raise RuntimeError("The clip has no playable video.")
        job.check()
        if replace:
            clean.replace(destination)
        else:
            clean.rename(destination)


def stage_asset(job, folder, name, content):
    with TemporaryDirectory(dir=folder) as temp:
        staged = Path(temp) / name
        staged.write_bytes(content)
        job.check()
        staged.replace(folder / name)


def audio_duration(job, root, original):
    probe = program("ffprobe")
    if not probe:
        return None
    with TemporaryDirectory(dir=root) as temp:
        staging = Path(temp)
        output = staging / "duration.txt"
        with output.open("wb") as handle:
            process(job, [probe, "-v", "error", "-show_entries", "format=duration", "-of",
                          "default=noprint_wrappers=1:nokey=1", str(original)], staging,
                    "Checking recording duration", seconds=30, output=handle)
        return float(output.read_text().strip())


def prepare_song(job, root, entry, device, clip=None):
    if re.fullmatch(KEY, entry):
        key = entry
        info = read_info(root / key)
    else:
        ident = youtube_id(entry)
        info = fetch_audio(job, root, ident)
        key = info["key"]
    folder = root / key
    original = next((p for p in folder.glob("original.*") if p.name in ORIGINALS and p.is_file()), None)
    if original is None:
        raise ValueError("Original audio is missing.")
    if not info.get("duration"):
        info["duration"] = audio_duration(job, root, original)
    if not (folder / "lyrics.lrc").is_file():
        tags = metadata(info)
        if not (tags["title"] and tags["artist"] and tags.get("duration")):
            raise ValueError("Timed lyrics need an artist, song title, and recording duration.")
        job.stage("Finding timed lyrics")
        lyrics = fetch_lyrics(tags["title"], tags["artist"], tags["duration"], info.get("video") or (key[3:] if key.startswith("yt-") else ""))
        stage_asset(job, folder, "lyrics.lrc", lyrics["text"].encode("utf-8"))
    if not clip and not (folder / "video.mp4").is_file():
        ident = info.get("video") or (key[3:] if key.startswith("yt-") else "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", ident):
            raise ValueError("This saved song has no video in its pack or YouTube source.")
        fetch_video(job, root, ident, folder / "video.mp4")
    separate(job, root, key, device)
    job.stage("Checking song files")
    check_song(job, folder, original.name, clip)
    if not (folder / "cover.jpg").is_file() and not info.get("pack"):
        job.stage("Поиск обложки")
        find_cover(folder, info)
        job.check()
    return folder, original.name, metadata(info)


def build_pack(job, root, entries, name, device, clips=None):
    with TemporaryDirectory(dir=root) as temp:
        return _build_pack(job, root, entries, name, device, clips or {}, Path(temp))


def _build_pack(job, root, entries, name, device, clips, staging):
    completed, failures = [], []
    videos = {}
    for index, entry in enumerate(entries, 1):
        progress(job, index, len(entries), entry)
        job.check()
        try:
            if entry in clips:
                videos[index] = staging / f"{index}.mp4"
                fetch_video(job, root, clips[entry], videos[index])
            completed.append(prepare_song(job, root, entry, device, videos.get(index)))
        except Cancelled:
            raise
        except (OSError, ValueError, RuntimeError) as error:
            failures.append({"source": entry, "error": str(error)})
    job.context = {}
    if failures:
        return {"pack": None, "prepared": len(completed), "failures": failures}
    job.stage("Writing ZIP")
    exports = root / "pack-exports"
    exports.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=exports) as temp:
        staged = Path(temp) / "pack.zip"
        write_pack(job, staged, name, completed, session_offsets(root), videos)
        job.check()
        staged.replace(exports / (job.id + ".zip"))
    return {"pack": f"/api/packs/{job.id}.zip", "prepared": len(completed), "failures": []}


def session_offsets(root):
    try:
        session = json.loads((root / "session.json").read_text(encoding="utf-8"))
        return {key: value for key, value in dict(session.get("offsets", [])).items()
                if type(value) in (float, int) and -30 <= value <= 30}
    except (ValueError, TypeError, OSError, AttributeError):
        return {}


def write_pack(job, path, name, songs, offsets=None, videos=None):
    offsets = offsets or {}
    def asset(index, folder, filename):
        if filename == "video.mp4" and videos and index in videos:
            return videos[index]
        return folder / filename
    if sum(asset(i,folder,item).stat().st_size for i,(folder, original, _) in enumerate(songs,1)
           for item in (original, *STEMS)) > MAX_PACK:
        raise ValueError("The pack exceeds the 12 GB transfer limit.")
    manifest = {"schema": SCHEMA, "name": name, "songs": []}
    with ZipFile(path, "w", ZIP_STORED) as archive:
        for index, (folder, original, tags) in enumerate(songs, 1):
            row = {"original": original, **tags}
            if folder.name in offsets:
                row["lyricOffset"] = offsets[folder.name]
            files = [original, *STEMS]
            if (folder / "cover.jpg").is_file():
                manifest["schema"] = ART_SCHEMA
                row["cover"] = True
                files.append("cover.jpg")
            manifest["songs"].append(row)
            for filename in files:
                with asset(index,folder,filename).open("rb") as source, archive.open(
                    f"songs/{index:03}/{filename}", "w", force_zip64=True
                ) as output:
                    while block := source.read(1024 * 1024):
                        job.check()
                        output.write(block)
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
    if path.stat().st_size > MAX_PACK:
        raise ValueError("The pack exceeds the 12 GB transfer limit.")


def exported_pack(path):
    with ZipFile(path) as archive:
        entry = archive.getinfo("manifest.json")
        if entry.file_size > 512 * 1024:
            raise ValueError("Invalid pack manifest.")
        manifest = json.loads(archive.read(entry))
    return {"name": str(manifest["name"])[:80], "songs": len(manifest["songs"]),
            "path": f"/api/packs/{path.name}"}


def list_exports(root):
    items = []
    for path in sorted((root / "pack-exports").glob("*.zip"), key=lambda file: file.stat().st_mtime, reverse=True):
        if not re.fullmatch(r"[a-f0-9]{32}", path.stem):
            continue
        try:
            items.append(exported_pack(path))
        except (BadZipFile, OSError, ValueError, KeyError, TypeError):
            continue
    return items


def import_pack(job, root, source, digest):
    job.stage("Checking pack")
    try:
        with ZipFile(source) as archive:
            members = archive.infolist()
            if len(members) > 1 + MAX_SONGS * 6:
                raise ValueError("The pack has too many files.")
            entries = {item.filename: item for item in members}
            if len(entries) != len(members) or sum(item.file_size for item in members) > MAX_PACK:
                raise ValueError("The pack has duplicate names or exceeds the size limit.")
            manifest_entry = entries.get("manifest.json")
            if not manifest_entry or manifest_entry.file_size > 512 * 1024:
                raise ValueError("The pack manifest is missing or invalid.")
            manifest = json.loads(archive.read(manifest_entry))
            songs = manifest.get("songs") if isinstance(manifest, dict) else None
            if (not isinstance(songs, list) or not 1 <= len(songs) <= MAX_SONGS or manifest.get("schema") not in (SCHEMA, ART_SCHEMA)):
                raise ValueError("Unsupported RRM pack format.")
            expected = {"manifest.json"}
            for index, row in enumerate(songs, 1):
                if not isinstance(row, dict) or row.get("original") not in ORIGINALS:
                    raise ValueError(f"Song {index} has an invalid original audio entry.")
                expected.update(f"songs/{index:03}/{name}" for name in (row["original"], *STEMS))
                if row.get("cover") is True and manifest["schema"] == ART_SCHEMA:
                    expected.add(f"songs/{index:03}/cover.jpg")
            if entries.keys() != expected or any(item.is_dir() or not item.file_size for item in members):
                raise ValueError("The pack is incomplete or contains unexpected files.")
            return save_import(job, root, archive, songs, digest, manifest)
    except (BadZipFile, KeyError, TypeError) as error:
        raise ValueError("Invalid or damaged RRM ZIP.") from error


def save_import(job, root, archive, songs, digest, manifest):
    with TemporaryDirectory(dir=root) as temp:
        staging = Path(temp)
        pending = []
        for index, tags in enumerate(songs, 1):
            original = tags["original"]
            progress(job, index, len(songs), str(tags.get("title") or "")[:250])
            job.stage("Importing pack")
            job.check()
            key = "file-" + sha256(f"rrm-pack:{digest}:{index}".encode()).hexdigest()
            target = root / key
            if target.is_dir():
                continue
            folder = staging / key
            folder.mkdir()
            files = [original, *STEMS]
            if tags.get("cover") is True and manifest["schema"] == ART_SCHEMA:
                files.append("cover.jpg")
            for filename in files:
                item = archive.getinfo(f"songs/{index:03}/{filename}")
                if filename == "cover.jpg" and item.file_size > MAX_COVER:
                    raise ValueError("Слишком большая обложка.")
                if filename == "lyrics.lrc" and item.file_size > LYRICS_LIMIT:
                    raise ValueError("The timed lyrics file is too large.")
                with archive.open(item) as source, (folder / filename).open("wb") as target_file:
                    while block := source.read(1024 * 1024):
                        job.check()
                        target_file.write(block)
                if filename == "cover.jpg" and not (folder / filename).read_bytes().startswith(b"\xff\xd8\xff"):
                    raise ValueError("Повреждённая обложка.")
            check_song(job, folder, original)
            info = metadata(tags)
            info["pack"] = str(manifest.get("name") or "RRM Pack")[:80]
            (folder / "track.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
            pending.append(folder)
        job.check()
        published = []
        try:
            for folder in pending:
                target = root / folder.name
                folder.rename(target)
                published.append(target)
        except OSError:
            for target in reversed(published):
                target.rename(staging / target.name)
            raise
    job.context = {}
    return {"imported": len(pending), "songs": len(songs), "name": str(manifest.get("name") or "RRM Pack")[:80]}
