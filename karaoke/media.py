from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache, wraps
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from secrets import token_hex
from shutil import copyfile, which
import subprocess
from subprocess import Popen
from tempfile import TemporaryDirectory
from threading import Event, Lock
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
import json
import os
import re
import sys
import time
import unicodedata

from .mdx import DML_DIR, MODEL, MODEL_SHA256, directml_config

VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
MODEL_HASH = "8726e21a"
GPU_PACKAGES = Path(__file__).resolve().parents[1] / "gpu-packages"
CUDA_INIT = "import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); runpy.run_module('demucs', run_name='__main__', alter_sys=True)"
MEDIA = {
    ".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
    ".flac": "audio/flac", ".ogg": "audio/ogg", ".opus": "audio/ogg",
    ".aac": "audio/aac", ".webm": "video/webm", ".mp4": "video/mp4",
}
YOUTUBE = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
TITLE_SPLIT = re.compile(r"\s+-\s+|\s*[–—―]\s*")
TITLE_TAG = re.compile(r"\[([^\[\]]+)\]|\(([^()]+)\)")
PROMO_TAG = re.compile(
    r"(?:official(?: (?:music video|video|audio|lyric video|lyrics|visualizer|mv))?"
    r"|music video|music clip|lyric video|lyrics|audio only|visualizer|hd|fhd|uhd|[248]k|1080p|2160p)"
    r"(?: (?:hd|fhd|uhd|[248]k|1080p|2160p))*", re.IGNORECASE
)
TRAILING_TAG = re.compile(r"\s*[-–—|]\s*((?:official\s+)?(?:music video|lyric video|lyrics|audio only|visualizer)|official audio)\s*$", re.IGNORECASE)
CLIP_TAG = re.compile(
    r"(?:official\s+(?:music\s+)?(?:video|mv|clip)|music\s+video|official\s+mv|video\s+oficial|"
    r"vídeo\s+oficial|videoclip\s+oficial|videoclipe(?:\s+oficial)?|clip\s+officiel|clip\s+vidéo|"
    r"offizielles\s+(?:musikvideo|video)|video\s+ufficiale|видеоклип|официальн(?:ый\s+клип|ое\s+видео)|"
    r"resm[iî]\s+(?:video\s+)?klip|video\s+klip|офіційний\s+кліп|"
    r"ミュージックビデオ|公式\s*mv|뮤직비디오|공식\s*mv|官方\s*mv|官方(?:音乐视频|音樂影片)|فيديو\s+كليب)",
    re.IGNORECASE,
)
NON_CLIP_TAG = re.compile(r"\b(?:lyric(?:s| video)|official audio|audio only|visualizer|karaoke|reaction|fan made)\b",
                          re.IGNORECASE)


def clip_title(title):
    return bool(CLIP_TAG.search(title) and not NON_CLIP_TAG.search(title))


def clean_title(value):
    def remove_tag(match):
        label = re.sub(r"[\s()/|–-]+", " ", match[1] or match[2]).strip()
        return " " if PROMO_TAG.fullmatch(label) or CLIP_TAG.fullmatch(label) else match[0]

    without_tags = TITLE_TAG.sub(remove_tag, value)
    trailer = TRAILING_TAG.search(without_tags)
    if trailer and (trailer[1].casefold().startswith("official ") or "|" in trailer[0] or
                    TITLE_SPLIT.search(without_tags[:trailer.start()])):
        without_tags = without_tags[:trailer.start()]
    for tag in reversed(list(CLIP_TAG.finditer(without_tags))):
        head = without_tags[:tag.start()].rstrip(" -–—|")
        if not without_tags[tag.end():].strip() and TITLE_SPLIT.search(head):
            without_tags = head
            break
    text = " ".join(without_tags.split()).strip(" |–—")
    return text.removesuffix(" -")


def track_labels(title, artist="", channel="", track=""):
    artist = " ".join(artist.split())
    if track:
        return {"title": clean_title(track) or track, "artist": artist}
    title = clean_title(title) or title.strip()
    parts = TITLE_SPLIT.split(title, maxsplit=1)
    if len(parts) == 2:
        prefix, name = (part.strip() for part in parts)
        if prefix and name and (not artist or artist.casefold() == prefix.casefold()):
            return {"title": name, "artist": artist or prefix}
    if not artist and channel.casefold().endswith(" - topic"):
        artist = channel[:-len(" - Topic")].strip()
    return {"title": title, "artist": artist}


def saved_track_labels(data):
    title = data.get("title") or ""
    labels = {} if data.get("labels_cleaned") else track_labels(title, data.get("artist") or "")
    return data | labels | {"is_clip": clip_title(data.get("raw_title") or title)}


def match_text(text):
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in text if char.isalnum())


def find_video_clip(job, root, title, artist, duration):
    matches = search_youtube(job, root, f"{artist} {title} official music video")["tracks"]
    expected = match_text(title), match_text(artist)
    candidates = [track for track in matches if track["is_clip"] and
                  (match_text(track["title"]), match_text(track["artist"])) == expected and
                  (not duration or isinstance(track["duration"], (int, float)) and abs(track["duration"] - duration) <= 25)]
    if not candidates:
        return {"clip": None}
    if duration:
        candidates.sort(key=lambda track: abs(track["duration"] - duration))
    return {"clip": candidates[0]}


def youtube_id(value):
    url = urlsplit(value.strip())
    if url.scheme != "https" or url.netloc not in YOUTUBE | {"youtu.be"}:
        raise ValueError("Paste an HTTPS YouTube video link.")
    if url.netloc == "youtu.be":
        ident = url.path.removeprefix("/")
    elif url.path == "/watch":
        ident = parse_qs(url.query).get("v", [""])[0]
    elif url.path.startswith(("/shorts/", "/live/")):
        ident = url.path.split("/")[2]
    else:
        ident = ""
    if not VIDEO_ID.fullmatch(ident):
        raise ValueError("The link must point to a single YouTube video.")
    return ident


def local_tools():
    override = os.environ.get("AKL_TOOL_DIR")
    return Path(override) if override else Path(__file__).resolve().parents[1] / "bin"


def program(name):
    exe = local_tools() / (name + (".exe" if sys.platform == "win32" else ""))
    return str(exe) if exe.is_file() else which(name)


def configured_browser(root):
    try:
        browser=(root/"youtube-browser.txt").read_text("ascii").strip()
    except OSError:
        return ""
    return browser if browser in ("firefox","chrome","edge","brave") else ""


def browser_args(root):
    browser=configured_browser(root)
    return ["--cookies-from-browser",browser] if browser else []


def youtube_runtime():
    for engine in ("deno", "node"):
        if executable := program(engine):
            return ["--js-runtimes", f"{engine}:{executable}"]
    return []


def missing_tools(*names):
    return [name for name in names if not program(name)]


def weights_path():
    value = os.environ.get("KARAOKE_WEIGHTS")
    if value:
        return Path(value)
    return Path(__file__).resolve().parents[1] / "models" / "955717e8-8726e21a.th"


class Cancelled(Exception):
    pass


class Job:
    def __init__(self):
        self.id = token_hex(16)
        self.stop = Event()
        self.context = {}
        self.status = {"stage": "Starting…", "state": "running"}

    def check(self):
        if self.stop.is_set():
            raise Cancelled()

    def stage(self, name, **details):
        self.status = {"stage": name, "state": "running", **self.context, **details}


class Jobs:
    def __init__(self):
        self.lock = Lock()
        self.entries = {}
        self.pool = ThreadPoolExecutor(max_workers=1)

    def start(self, action):
        with self.lock:
            if any(job.status["state"] == "running" for job in self.entries.values()):
                raise ValueError("Wait for the current search, import, or separation to finish.")
            if len(self.entries) >= 24:
                self.entries.pop(next(iter(self.entries)))
            job = Job()
            self.entries[job.id] = job
            self.pool.submit(self.run, job, action)
        return job.id

    @staticmethod
    def run(job, action):
        try:
            job.check()
            result = action(job)
            job.status = {"state": "ready", "result": result}
        except Cancelled:
            job.status = {"state": "cancelled"}
        except Exception as error:
            job.status = {"state": "error", "error": str(error)}

    def close(self):
        for job in self.entries.values():
            job.stop.set()
        self.pool.shutdown(wait=True, cancel_futures=True)


def tail(path, limit=2048):
    with path.open("rb") as reader:
        reader.seek(max(0, path.stat().st_size - limit))
        return reader.read().decode("utf-8", errors="replace")


def command_progress(log):
    matches = re.findall(r"(\d{1,3})%([^\r\n]*)", log)
    if not matches:
        return {"percent": None, "eta": None}
    value, detail = matches[-1]
    percent = min(100, int(value))
    eta = None
    time_left = re.search(r"<((?:\d+:){1,2}\d{2}),", detail)
    if time_left and 10 <= percent < 100:
        eta = 0
        for field in time_left[1].split(":"):
            eta = eta * 60 + int(field)
    return {"percent": percent, "eta": eta}


def process(job, command, folder, phase, seconds=7200, output=None, log_name="progress.log"):
    env = dict(os.environ, OMP_NUM_THREADS="2", MKL_NUM_THREADS="2")
    # Demucs invokes FFmpeg and FFprobe by name, including in portable builds.
    local_bin = local_tools()
    env["PATH"] = str(local_bin) + os.pathsep + env.get("PATH", "")
    if sys.platform == "darwin":
        env["PYTORCH_ENABLE_MPS_FALLBACK"] = "1"
    job.stage(phase, elapsed=0)
    job.check()
    log = folder / log_name
    started = time.monotonic()
    with log.open("wb") as stream, Popen(
        command, stdin=-3, stdout=output or stream, stderr=stream, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), env=env
    ) as child:
        while child.poll() is None:
            if job.stop.wait(.35):
                child.kill()
                child.wait()
                raise Cancelled()
            elapsed = int(time.monotonic() - started)
            if elapsed >= seconds:
                child.kill()
                child.wait()
                raise RuntimeError(f"{phase} timed out.")
            job.stage(phase, elapsed=elapsed, **command_progress(tail(log)))
        if child.returncode:
            details = tail(log, 1200).strip().splitlines()
            detail = details[-1][:350] if details else f"process exited with code {child.returncode}"
            raise RuntimeError(f"{phase}: {detail}")
        job.check()


def search_youtube(job, root, query):
    downloader = program("yt-dlp")
    if not downloader:
        raise ValueError("YouTube search needs yt-dlp. Run Setup-YouTube.cmd in the app folder.")
    with TemporaryDirectory(dir=root) as temp:
        staging = Path(temp)
        result = staging / "matches.json"
        command = [downloader, "--ignore-config", "--no-cache-dir", "--flat-playlist",
                   "--skip-download", "--dump-single-json", "--socket-timeout", "10", "--retries", "1",
                   *youtube_runtime(), "--", "ytsearch8:" + query]
        with result.open("wb") as output:
            process(job, command, staging, "Searching YouTube", seconds=35, output=output)
        payload = json.loads(result.read_text(encoding="utf-8"))
    matches = []
    seen = set()
    for entry in payload.get("entries", []) or []:
        if not isinstance(entry, dict):
            continue
        ident = entry.get("id") or ""
        if not isinstance(ident, str) or not VIDEO_ID.fullmatch(ident) or ident in seen:
            continue
        seen.add(ident)
        raw_title = entry.get("title") or "YouTube video"
        channel = entry.get("channel") or entry.get("uploader") or ""
        labels = track_labels(raw_title, entry.get("artist") or "", channel, entry.get("track") or "")
        matches.append({"id": ident, **labels, "raw_title": raw_title, "channel": channel,
                        "is_clip": clip_title(raw_title),
                        "duration": entry.get("duration")})
    return {"tracks": matches[:8]}


def fetch_audio(job, root, ident):
    folder = root / ("yt-" + ident)
    original = folder / "original.mp3"
    metadata = folder / "track.json"
    if original.is_file() and metadata.is_file():
        return saved_track_labels(json.loads(metadata.read_text(encoding="utf-8")))
    downloader = program("yt-dlp")
    ffmpeg = program("ffmpeg")
    if missing := missing_tools("yt-dlp", "ffmpeg", "ffprobe"):
        raise ValueError("Missing: " + ", ".join(missing) + ". Run Setup-YouTube.cmd in the app folder.")
    with TemporaryDirectory(dir=root) as temp:
        staging = Path(temp)
        args = [downloader, "--ignore-config", "--no-playlist", "--no-cache-dir",
                "--max-filesize", "100M", "--match-filters", "duration <= 900 & !is_live",
                "--socket-timeout", "15", "--retries", "2", "--newline", "--no-warnings",
                "--write-info-json", "--ffmpeg-location", str(Path(ffmpeg).parent),
                "-f", "bestaudio/best", "-x", "--audio-format", "mp3", "--audio-quality", "192K",
                "-o", str(staging / "original.%(ext)s")]
        process(job, args + youtube_runtime() + browser_args(root) + ["--", "https://www.youtube.com/watch?v=" + ident], staging,
                "Importing audio", seconds=480)
        info = staging / "original.info.json"
        audio = staging / "original.mp3"
        if not info.is_file() or not audio.is_file():
            raise ValueError("No audio downloaded. Use a single non-live clip up to 15 minutes.")
        data = json.loads(info.read_text(encoding="utf-8"))
        raw_title = data.get("title") or "YouTube track"
        labels = track_labels(raw_title, data.get("artist") or "",
                              data.get("channel") or data.get("uploader") or "", data.get("track") or "")
        result = {"audio": f"/media/{folder.name}/original.mp3", "key": folder.name, **labels,
                  "raw_title": raw_title, "labels_cleaned": True, "is_clip": clip_title(raw_title),
                  "duration": data.get("duration"), "video": ident}
        job.check()
        folder.mkdir(exist_ok=True)
        audio.replace(original)
        (staging / "track.json").write_text(json.dumps(result), encoding="utf-8")
        (staging / "track.json").replace(metadata)
        return result


def cuda_install_ready():
    return sys.version_info[:2] == (3, 11) and (GPU_PACKAGES / "ready").is_file()


@lru_cache(maxsize=1)
def cuda_driver_available():
    if sys.platform != "win32":
        return True
    import ctypes
    try:
        driver=ctypes.WinDLL("nvcuda.dll")
        count=ctypes.c_int()
        return driver.cuInit(0)==0 and driver.cuDeviceGetCount(ctypes.byref(count))==0 and count.value>0
    except (OSError,AttributeError):
        return False


def cuda_available_to_app():
    if not cuda_driver_available():
        return False
    if cuda_install_ready():
        return True
    try:
        return "+cu" in version("torch")
    except PackageNotFoundError:
        return False


@lru_cache(maxsize=1)
def mps_available():
    if sys.platform != "darwin":
        return False
    try:
        probe = subprocess.run(
            [sys.executable, "-I", "-c",
             "import torch; assert torch.backends.mps.is_available(); torch.ones(1, device='mps').cpu()"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        return probe.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def demucs_command(device, cuda_packages=None):
    if device == "cuda" and (cuda_packages is not None or cuda_install_ready()):
        return [sys.executable, "-u", "-c", CUDA_INIT, str(cuda_packages or GPU_PACKAGES)]
    if device == "mps":
        return [sys.executable, "-u", "-c", "from karaoke.media import run_mps_demucs; run_mps_demucs()"]
    return [sys.executable, "-u", "-m", "demucs"]


def mps_convolution(operation):
    """Keep the original model and retry only a convolution hit by the Metal size guard."""
    cpu_shapes = set()

    @wraps(operation)
    def run(input, weight, bias=None, *args, **kwargs):
        if input.device.type != "mps":
            return operation(input, weight, bias, *args, **kwargs)
        key = (input.shape, weight.shape, repr(args), repr(kwargs))
        if key not in cpu_shapes:
            try:
                return operation(input, weight, bias, *args, **kwargs)
            except NotImplementedError as error:
                if "65536" not in str(error) or "MPS device" not in str(error):
                    raise
                cpu_shapes.add(key)
                print(f"Metal: {operation.__name__}{tuple(input.shape)} exceeds the size limit; "
                      "running this convolution on CPU.", file=sys.stderr)
        result = operation(input.cpu(), weight.cpu(), None if bias is None else bias.cpu(), *args, **kwargs)
        return result.to(input.device)

    return run


def run_mps_demucs():
    # PyTorch's dispatcher fallback does not catch this exception inside a Metal kernel.
    # Limit the workaround to this subprocess so it cannot change other models or backends.
    import runpy
    import torch.nn.functional as functional
    for name in ("conv1d", "conv2d", "conv_transpose1d", "conv_transpose2d"):
        setattr(functional, name, mps_convolution(getattr(functional, name)))
    runpy.run_module("demucs", run_name="__main__", alter_sys=True)


def separate(job, root, key, device, cuda_packages=None):
    folder = root / key
    original = next(folder.glob("original.*"), None)
    if not original:
        raise ValueError("Import audio before separating.")
    result = {"instrumental": f"/media/{key}/instrumental.mp3",
              "vocals": f"/media/{key}/vocals.mp3"}
    if all((folder / (name + ".mp3")).is_file() and (folder / (name + ".mp3")).stat().st_size for name in result):
        return result | {"cached": True}
    automatic = device == "auto"
    if automatic:
        if cuda_available_to_app():
            device = "cuda"
        elif mps_available():
            device = "mps"
        else:
            device = "directml" if directml_config() else "cpu"
    if device == "mps" and not mps_available():
        raise ValueError("Metal acceleration is unavailable. Select Auto or CPU.")
    if device == "directml":
        try:
            separate_directml(job,root,folder,original)
        except RuntimeError as error:
            if not automatic:
                raise
            print(f"DirectML failed in Auto: {error}",file=sys.stderr)
            job.stage("DirectML unavailable; using CPU")
            device = "cpu"
        else:
            return result | {"cached":False,"device":"directml"}
    if device == "cuda" and cuda_packages is None and not cuda_available_to_app():
        raise ValueError("NVIDIA setup is incomplete. Run Setup-NVIDIA.cmd in this project folder, or use Auto for CPU.")
    ffmpeg = program("ffmpeg")
    weights = weights_path()
    if not ffmpeg or not weights.is_file():
        raise ValueError("Separation needs FFmpeg and the local htdemucs weights. See the setup guide.")
    job.stage("Checking the local model", elapsed=0)
    with weights.open("rb") as handle:
        digest = sha256()
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            job.check()
            digest.update(block)
    if not digest.hexdigest().startswith(MODEL_HASH):
        raise ValueError("The local htdemucs checkpoint has an unexpected checksum.")
    with TemporaryDirectory(dir=root) as temp:
        staging = Path(temp)
        repo = staging / "model"
        repo.mkdir()
        copyfile(weights, repo / f"955717e8-{MODEL_HASH}.th")
        wav = staging / "song.wav"
        process(job, [ffmpeg, "-nostdin", "-v", "error", "-i", str(original), "-t", "901",
                      "-ac", "2", "-ar", "44100", str(wav)], staging, "Decoding audio")
        import wave
        with wave.open(str(wav), "rb") as handle:
            if handle.getnframes() > 900 * handle.getframerate():
                raise ValueError("Separation currently supports tracks up to 15 minutes.")
        log_name = "demucs.log"
        def render(backend):
            process(job, [*demucs_command(backend, cuda_packages), "--repo", str(repo), "-n", "955717e8",
                          "-d", backend, "--shifts", "0", "--segment", "4", "-j", "1",
                          "--two-stems", "vocals", "--clip-mode", "clamp", "--mp3",
                          "--mp3-bitrate", "192",
                          "-o", str(staging / "separated"), str(wav)], staging,
                    f"Separating vocals ({backend.upper()})", log_name=log_name)

        try:
            render(device)
        except RuntimeError as error:
            if automatic and device == "mps":
                print(f"Metal separation failed in Auto: {error}", file=sys.stderr)
                job.stage("Metal unavailable; using CPU")
                device = "cpu"
                render(device)
            elif device == "cuda" and "Torch not compiled with CUDA enabled" in str(error):
                raise RuntimeError("CUDA is unavailable in this runtime. Run Setup-NVIDIA.cmd or select CPU.") from error
            else:
                raise
        finally:
            log = staging / log_name
            if log.is_file():
                try:
                    log.replace(folder / "separation.log")
                except OSError:
                    pass
        stems = staging / "separated" / "955717e8" / "song"
        outputs = {"instrumental": stems / "no_vocals.mp3", "vocals": stems / "vocals.mp3"}
        if not all(path.is_file() and path.stat().st_size for path in outputs.values()):
            raise RuntimeError("Demucs finished without producing both audio tracks.")
        job.check()
        for name, path in outputs.items():
            path.replace(folder / (name + ".mp3"))
        return result | {"cached": False, "device": device}


def separate_directml(job, root, folder, original):
    import wave
    config = directml_config()
    ffmpeg = program("ffmpeg")
    if not config or not ffmpeg:
        raise ValueError("Install and verify DirectML and FFmpeg in AKL Settings.")
    digest = sha256()
    with (DML_DIR / MODEL).open("rb") as model:
        for chunk in iter(lambda:model.read(1024**2), b""):
            job.check()
            digest.update(chunk)
    if digest.hexdigest() != MODEL_SHA256:
        raise ValueError("The DirectML model failed its checksum.")
    with TemporaryDirectory(dir=root) as temp:
        staging = Path(temp)
        source = staging / "song.wav"
        process(job,[ffmpeg,"-nostdin","-v","error","-i",str(original),"-t","901","-ac","2",
                     "-ar","44100","-c:a","pcm_s16le",str(source)],staging,"Decoding audio")
        with wave.open(str(source),"rb") as input_audio:
            if input_audio.getnframes() > 900 * input_audio.getframerate():
                raise ValueError("Separation currently supports tracks up to 15 minutes.")
        process(job,[sys.executable,"-E","-s",str(Path(__file__).with_name("mdx.py")),
                     str(source),str(staging),"--adapter",str(config["adapter"])],
                staging,"Separating vocals (DirectML)")
        for name in ("instrumental","vocals"):
            process(job,[ffmpeg,"-nostdin","-v","error","-i",str(staging / (name+".wav")),
                         "-c:a","libmp3lame","-b:a","192k",str(staging / (name+".mp3"))],
                    staging,"Encoding " + name)
        job.check()
        for name in ("instrumental","vocals"):
            (staging / (name+".mp3")).replace(folder / (name+".mp3"))


_amll_cache = (0, b"")


def amll_matches(title, artist):
    global _amll_cache
    def norm(s):
        return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", s).casefold().replace("ё","е"))
    title, artist = norm(title), norm(artist)
    if not title or not artist:
        raise ValueError("Укажите название и исполнителя или вставьте ссылку на песню.")
    expires, data = _amll_cache
    if time.monotonic() >= expires:
        url = "https://raw.githubusercontent.com/amll-dev/amll-ttml-db/main/metadata/raw-lyrics-index.jsonl"
        try:
            with urlopen(url, timeout=15) as reply:
                data = reply.read(12_000_001)
        except OSError as error:
            raise ValueError("Не удалось скачать каталог AMLL с GitHub. Попробуйте ссылку на трек.") from error
        if not data or len(data) > 12_000_000:
            raise ValueError("Не удалось прочитать каталог AMLL. Попробуйте ссылку на трек.")
    matches = []
    for row in data.splitlines():
        if not row.strip():
            continue
        item = json.loads(row)
        tags = dict(item["metadata"])
        name = item["rawLyricFile"]
        if (re.fullmatch(r"[a-zA-Z0-9_-]+\.ttml", name)
                and title in map(norm,tags.get("musicName",[]))
                and artist in map(norm,tags.get("artists",[]))):
            matches.append(("raw",name[:-5]))
    if time.monotonic() >= expires:
        _amll_cache = (time.monotonic() + 3600, data)
    if not matches:
        raise ValueError("В AMLL нет совпадения. Уберите пометки вроде Official Video, укажите одного исполнителя или попробуйте LRCLIB.")
    return matches[::-1]


def fetch_amll(title, artist, duration, link=""):
    """Look up community TTML by public track ID. Never request a pasted URL."""
    ids = []
    if link:
        parsed = urlsplit(link)
        if parsed.scheme == "https" and parsed.netloc == "open.spotify.com":
            match = re.fullmatch(r"/(?:intl-[a-z-]+/)?track/([A-Za-z0-9]{22})/?", parsed.path)
            if match:
                ids.append(("spotify", match[1]))
        elif parsed.scheme == "https" and parsed.netloc == "music.apple.com":
            ident = parse_qs(parsed.query).get("i", [""])[0]
            if not ident and "/song/" in parsed.path:
                ident = parsed.path.rstrip("/").split("/")[-1]
            if re.fullmatch(r"[0-9]{1,15}", ident):
                ids.append(("am", ident))
        if not ids:
            raise ValueError("Нужна полная ссылка на песню Spotify или Apple Music.")
    else:
        ids = amll_matches(title, artist)
    for service, ident in list(dict.fromkeys(ids))[:3]:
        url = f"https://raw.githubusercontent.com/amll-dev/amll-ttml-db/main/{service}-lyrics/{ident}.ttml"
        try:
            with urlopen(url, timeout=12) as reply:
                raw = reply.read(1_000_001)
        except HTTPError as error:
            if error.code == 404:
                continue
            raise ValueError(f"AMLL · HTTP {error.code}") from error
        except OSError as error:
            raise ValueError("База AMLL недоступна.") from error
        if len(raw) > 1_000_000:
            raise ValueError("Файл AMLL слишком большой.")
        return {"ttml": raw.decode("utf-8-sig"), "provider": "AMLL"}
    raise ValueError("В AMLL нет файла для этой версии. Очистите поле ссылки и попробуйте поиск по названию или LRCLIB.")


def fetch_lyrics(title, artist, duration, video=""):
    """Choose portable LRC for packs. TTML conversion runs in the desktop player."""
    from .online import lyric_candidates
    fallback = None
    for provider in ("unison","lrcmux","lrclib","lrcred"):
        try:
            rows = lyric_candidates(provider,title,artist,duration,video)
        except (ValueError,OSError):
            continue
        for row in rows:
            text = row.get("text") or ""
            if not re.search(r"\[\d+:\d+", text):
                continue
            if row.get("duration") and abs(float(row["duration"])-duration)>8:
                continue
            if re.search(r"<\d+:\d+",text):
                return row
            fallback = fallback or row
        if fallback and provider != "unison":
            return fallback
    raise ValueError("No matching timed lyrics found.")
