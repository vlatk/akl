from hashlib import sha256
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Thread
from urllib.parse import quote, urlsplit
import argparse
import json
import math
import mimetypes
import os
import re
import subprocess
import sys
import webbrowser

from .media import (MEDIA, Job, Jobs, cuda_available_to_app, fetch_audio, fetch_lyrics, find_video_clip, mps_available, program, saved_track_labels, search_youtube, separate,
                    weights_path, youtube_id, youtube_runtime)
from .packs import KEY, MAX_PACK, MAX_SONGS, build_pack, import_pack, list_exports, clip_source, save_clip
from .covers import MAX_IMAGE, cover_info, find_cover, local_tags, square, store
from .mix import MixCache
from .fonts import font_file, font_stylesheet, install_satoshi
from .mdx import directml_config
from .online import artwork_candidates, import_playlist, install_update, lyric_candidates, playlist_source, updates_status

WEB = Path(__file__).with_name("web")
STATIC = {"/": "index.html", "/stage": "stage.html", "/style.css": "style.css", "/harbor.jpg": "harbor.jpg",
          "/app.js": "app.js", "/lyrics.js": "lyrics.js", "/stage.js": "stage.js",
          "/demo.wav": "demo.wav", "/demo.lrc": "demo.lrc",
          "/demo-vocals.wav": "demo-vocals.wav", "/demo-instrumental.wav": "demo-instrumental.wav"}
JOB = re.compile(r"[a-f0-9]{32}")
LIMIT = 170 * 1024 * 1024
SONG = "(?:" + KEY + "|demo)"


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, path, port):
        self.cache = path
        self.cache.mkdir(parents=True, exist_ok=True)
        self.jobs = Jobs()
        self.mix = MixCache()
        super().__init__(("127.0.0.1", port), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = "http://" + self.host


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def log_message(self, fmt, *args):
        pass

    def end_headers(self):
        self.send_header("Content-Security-Policy", "default-src 'self'; base-uri 'none'; "
                         "frame-ancestors 'none'; frame-src https://www.youtube.com; "
                         "script-src 'self' https://www.youtube.com https://s.ytimg.com; "
                         "media-src 'self' blob:; img-src 'self' blob: https://i.ytimg.com; "
                         "font-src 'self' https://cdn.fontshare.com; form-action 'none'")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def json(self, data, status=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", len(body))
        try:
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
            # A background search may finish after a window has already closed.
            self.close_connection = True

    def guard(self, mutate=False):
        if self.headers.get("Host") != self.server.host:
            self.json({"error": "Invalid local host."}, 403)
            return False
        if mutate and (self.headers.get("Origin") != self.server.origin or
                       self.headers.get("X-Karaoke") != "1"):
            self.json({"error": "Local app origin required."}, 403)
            return False
        return True

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self.guard():
            return
        path = urlsplit(self.path).path
        if path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        if path in STATIC:
            self.file(WEB / STATIC[path])
            return
        if path == "/font/satoshi-bold.otf":
            self.file(WEB / "Satoshi-Bold.otf", content_type="font/otf")
            return
        if path == "/font/satoshi.css":
            css=font_stylesheet(self.server.cache)
            self.send_response(200)
            self.send_header("Content-Type","text/css")
            self.send_header("Content-Length",str(len(css)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(css)
            return
        if path == "/font/satoshi-bold.woff2":
            self.file(font_file(self.server.cache),content_type="font/woff2")
            return
        mix = re.fullmatch(r"/mix/(" + SONG + r")\.wav", path)
        if mix:
            try:
                self.file(self.server.mix.get(self.server.cache, mix[1], WEB))
            except (OSError, ValueError, ImportError, subprocess.SubprocessError):
                self.json({"error": "Не удалось подготовить синхронные дорожки."}, 422)
            return
        if path == "/api/session":
            try:
                data = json.loads((self.server.cache / "session.json").read_text(encoding="utf-8"))
            except (ValueError, OSError):
                data = {}
            self.json(data if isinstance(data, dict) else {})
            return
        if path == "/api/youtube-browser":
            from .media import configured_browser
            self.json({"browser":configured_browser(self.server.cache)})
            return
        if path == "/api/status":
            self.json({"ffmpeg": bool(program("ffmpeg")), "ffprobe": bool(program("ffprobe")),
                       "download": bool(program("yt-dlp")), "runtime": bool(youtube_runtime()),
                       "weights": weights_path().is_file(), "cuda": cuda_available_to_app(),
                       "directml":directml_config(), "mps":mps_available(), "platform":sys.platform})
            return
        if path == "/api/cover/demo":
            self.json(cover_info(self.server.cache / "demo"))
            return
        if path == "/api/library":
            tracks = []
            for folder in self.server.cache.iterdir():
                if not re.fullmatch(KEY, folder.name):
                    continue
                original = next((p for p in folder.glob("original.*")
                                 if p.suffix in MEDIA and p.is_file() and p.stat().st_size), None)
                if not original or not (folder / "track.json").is_file():
                    continue
                try:
                    data = json.loads((folder / "track.json").read_text(encoding="utf-8"))
                except (ValueError, OSError):
                    continue
                if not isinstance(data, dict) or not isinstance(data.get("title"), str) or any(
                        not isinstance(data.get(field, ""), str) for field in ("artist", "raw_title")):
                    continue
                data = saved_track_labels(data)
                data.update(cover_info(folder))
                data.update(key=folder.name, audio=f"/media/{folder.name}/{original.name}")
                if all((folder / f).is_file() and (folder / f).stat().st_size
                       for f in ("instrumental.mp3", "vocals.mp3")):
                    for stem in ("instrumental", "vocals"):
                        data[stem] = f"/media/{folder.name}/{stem}.mp3"
                for field, asset in (("localClip", "video.mp4"), ("localLyrics", "lyrics.lrc")):
                    if (folder / asset).is_file():
                        data[field] = f"/media/{folder.name}/{asset}"
                tracks.append(data)
            self.json(sorted(tracks, key=lambda track: str(track.get("title", "")).casefold()))
            return
        if path == "/api/catalog/packs":
            names=self.server.cache/"catalog-packs"
            self.json(sorted(p.read_text("utf8") for p in names.glob("*.txt")))
            return
        if path == "/api/packs":
            self.json(list_exports(self.server.cache))
            return
        if path.startswith("/api/job/"):
            ident = path.removeprefix("/api/job/")
            job = self.server.jobs.entries.get(ident) if JOB.fullmatch(ident) else None
            self.json(job.status if job else {"error": "Job unavailable."}, 200 if job else 404)
            return
        pack = re.fullmatch(r"/api/packs/([a-f0-9]{32})\.zip", path)
        if pack:
            name = next((item["name"] for item in list_exports(self.server.cache) if item["path"] == path), "RRM-Karaoke-Pack")
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "RRM-Karaoke-Pack"
            self.file(self.server.cache / "pack-exports" / (pack[1] + ".zip"), name + ".zip")
            return
        artwork = re.fullmatch(r"/media/(" + SONG + r")/cover\.jpg", path)
        scene = re.fullmatch(r"/scene/([a-f0-9]{64}\.(?:png|jpe?g|webp|mp4|webm))", path)
        if scene:
            self.file(self.server.cache / "scene-assets" / scene[1])
            return
        if artwork:
            self.file(self.server.cache / artwork[1] / "cover.jpg")
            return
        match = re.fullmatch(r"/media/(" + KEY + r")/((?:original|instrumental|vocals)\.[a-z0-9]+|video\.mp4|lyrics\.lrc)", path)
        if match:
            file = self.server.cache.joinpath(*match.groups())
            if (file.suffix in MEDIA or file.name == "lyrics.lrc") and file.is_file():
                self.file(file)
                return
        self.json({"error": "Not found."}, 404)

    def file(self, file, download=None, content_type=None):
        if not file.is_file():
            self.json({"error": "File unavailable."}, 404)
            return
        size = file.stat().st_size
        left, right = 0, size - 1
        byte_range = self.headers.get("Range")
        if byte_range:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", byte_range)
            if match:
                first, last = match.groups()
                if not first and not last:
                    match = None
                elif first:
                    left, right = int(first), min(right, int(last)) if last else right
                else:
                    left = max(0, size - int(last))
            if not match or left > right:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        self.send_response(206 if byte_range else 200)
        self.send_header("Content-Type", content_type or MEDIA.get(file.suffix) or mimetypes.guess_type(file.name)[0]
                         or "application/octet-stream")
        self.send_header("Content-Length", right - left + 1)
        self.send_header("Accept-Ranges", "bytes")
        if download:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(download, safe=""))
        if byte_range:
            self.send_header("Content-Range", f"bytes {left}-{right}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with file.open("rb") as stream:
                stream.seek(left)
                remaining = right - left + 1
                while remaining and (block := stream.read(min(remaining, 128 * 1024))):
                    self.wfile.write(block)
                    remaining -= len(block)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
            pass

    def length(self, maximum):
        size = int(self.headers.get("Content-Length", 0))
        if self.headers.get("Transfer-Encoding") or not 1 <= size <= maximum:
            raise ValueError(f"Data must be between 1 byte and {maximum // 1024} KiB.")
        return size

    def do_POST(self):
        if not self.guard(mutate=True):
            return
        try:
            path = urlsplit(self.path).path
            if path == "/api/upload":
                self.upload()
                return
            if path == "/api/packs/import":
                self.upload_pack()
                return
            if path == "/api/scene/file":
                self.upload_scene()
                return
            cover = re.fullmatch(r"/api/cover/(" + SONG + r")/(file|auto|album|youtube)", path)
            if cover:
                folder = self.server.cache / cover[1]
                if cover[1] == "demo":
                    folder.mkdir(exist_ok=True)
                    info = {"title": "Late Lights", "artist": "RRM Demo"}
                elif not (folder / "track.json").is_file():
                    raise ValueError("Сначала откройте песню в каталоге.")
                else:
                    info = saved_track_labels(json.loads((folder / "track.json").read_text(encoding="utf-8")))
                if cover[2] == "file":
                    size = self.length(MAX_IMAGE)
                    data = self.rfile.read(size)
                    if len(data) != size:
                        raise ValueError("Загрузка обложки прервалась.")
                    self.json(store(folder, square(data)))
                else:
                    query = json.loads(self.rfile.read(self.length(4096)))
                    if cover[2] == "album" and isinstance(query, dict):
                        for label in ("title", "artist"):
                            info[label] = str(query.get(label, "")).strip()[:250]
                    self.json(find_cover(folder, info, cover[2]))
                return
            asset = re.fullmatch(r"/api/song-assets/(" + KEY + r")/(video\.mp4|lyrics\.lrc)", path)
            if asset:
                self.upload_song_asset(*asset.groups())
                return
            if path == "/api/session":
                session = json.loads(self.rfile.read(self.length(512 * 1024)))
                if not isinstance(session, dict):
                    raise ValueError("Invalid session.")
                payload = {key: session[key] for key in ("queue", "history", "favorites", "pack", "packClips", "name", "offsets", "scene", "language", "theme")
                           if key in session}
                with NamedTemporaryFile(dir=self.server.cache, delete=False) as stream:
                    staged = Path(stream.name)
                    stream.write(json.dumps(payload).encode())
                try:
                    staged.replace(self.server.cache / "session.json")
                finally:
                    staged.unlink(missing_ok=True)
                self.json({"ok": True})
                return
            data = json.loads(self.rfile.read(self.length((384 if path == "/api/packs/build" else 16) * 1024)))
            if not isinstance(data, dict):
                raise ValueError("Invalid request.")
            root = self.server.cache
            if path == "/api/packs/build":
                entries = data.get("entries")
                name = str(data.get("name") or "Karaoke Pack").strip()[:80]
                device = data.get("device", "auto")
                if data.get("permission") is not True:
                    raise ValueError("Confirm that you can download and transfer the pack media.")
                if (not isinstance(entries, list) or not 1 <= len(entries) <= MAX_SONGS or
                    not all(isinstance(item, str) and 1 <= len(item) <= 500 for item in entries) or
                    device not in ("auto", "cpu", "cuda", "directml", "mps")):
                    raise ValueError("Add up to 100 supported songs.")
                for entry in entries:
                    if not re.fullmatch(KEY, entry):
                        youtube_id(entry)
                clips = data.get("clips", {})
                if not isinstance(clips, dict) or any(k not in entries or not isinstance(v,str) for k,v in clips.items()):
                    raise ValueError("Неверный список клипов.")
                clips = {k:clip_source(v) for k,v in clips.items()}
                self.json({"job": self.server.jobs.start(lambda job: build_pack(job, root, entries, name, device, clips))}, 202)
            elif path == "/api/youtube-browser":
                browser=data.get("browser")
                if browser not in ("","firefox","edge","chrome","brave"):
                    raise ValueError("Unknown browser")
                (root/"youtube-browser.txt").write_text(browser,encoding="ascii")
                self.json({"ok":True})
            elif path == "/api/catalog/edit":
                key=str(data.get("key",""))
                if not re.fullmatch(KEY,key):
                    raise ValueError("Invalid song")
                folder=root/key
                meta=folder/"track.json"
                if not meta.is_file():
                    raise ValueError("Song unavailable")
                info=json.loads(meta.read_text("utf8"))
                previous=info.get("pack")
                if isinstance(previous,str) and previous:
                    names=root/"catalog-packs"
                    names.mkdir(exist_ok=True)
                    (names/(sha256(previous.encode()).hexdigest()+".txt")).write_text(previous,"utf8")
                if data.get("action")=="remove":
                    import uuid
                    trash=root/"catalog-trash"
                    trash.mkdir(exist_ok=True)
                    folder.rename(trash/(key+"-"+uuid.uuid4().hex))
                elif data.get("action")=="move":
                    pack=str(data.get("pack","")).strip()
                    if not pack or len(pack)>80:
                        raise ValueError("Invalid pack name")
                    info["pack"]=pack
                    with NamedTemporaryFile(dir=folder,delete=False) as tmp:
                        tmp.write(json.dumps(info,ensure_ascii=False).encode("utf8"))
                    Path(tmp.name).replace(meta)
                else:
                    raise ValueError("Unknown catalog action")
                self.json({"ok":True})
            elif path == "/api/clip/source":
                self.json({"url":clip_source(str(data.get("url","")))})
            elif path == "/api/lyrics/amll":
                from .media import fetch_amll
                self.json(fetch_amll(str(data.get("title","")).strip()[:250],
                                     str(data.get("artist","")).strip()[:250],
                                     float(data.get("duration") or 0),
                                     str(data.get("link","")).strip()))
            elif path == "/api/lyrics/search":
                provider = data.get("provider")
                link = str(data.get("link") or "").strip()[:2048] if provider=="unison" else ""
                title = str(data.get("title","")).strip()[:250]
                artist = str(data.get("artist","")).strip()[:250]
                if not title and not link and not (provider=="unison" and data.get("video")):
                    raise ValueError("Enter a song title.")
                duration = float(data.get("duration") or 0)
                self.json({"results":lyric_candidates(provider, title, artist,
                                                      duration if 0 < duration < 86400 else 0,
                                                      str(data.get("video") or ""),link)})
            elif path == "/api/cover/search":
                self.json({"images":artwork_candidates(str(data.get("title",""))[:250],
                                                       str(data.get("artist",""))[:250],
                                                       str(data.get("video") or ""))})
            elif path == "/api/scene/timing":
                urls = data.get("urls")
                if not isinstance(urls,list) or len(urls)>30:
                    raise ValueError("Invalid background playlist.")
                durations = []
                for url in urls:
                    asset = re.fullmatch(r"/scene/([a-f0-9]{64}\.(?:mp4|webm))", str(url))
                    durations.append(self.scene_duration(root/"scene-assets"/asset[1]) if asset else None)
                self.json({"durations":durations})
            elif path == "/api/packs/playlist":
                source, ident = playlist_source(str(data.get("url","")).strip())
                limit = min(MAX_SONGS, max(1,int(data.get("limit",MAX_SONGS))))
                self.json({"job":self.server.jobs.start(lambda job:import_playlist(job,root,source,ident,limit))},202)
            elif path == "/api/update/check":
                self.json(updates_status())
            elif path == "/api/update/install":
                kind = data.get("kind")
                if kind not in ("tools","cuda","app","directml"):
                    raise ValueError("Unknown update component.")
                adapter = data.get("adapter",0)
                if kind=="directml" and (type(adapter) is not int or not 0 <= adapter <= 15):
                    raise ValueError("Select a DirectML adapter number between 0 and 15.")
                self.json({"job":self.server.jobs.start(lambda job:install_update(job,kind,adapter))},202)
            elif path == "/api/font/install":
                self.json({"job":self.server.jobs.start(lambda job:install_satoshi(job,root))},202)
            elif path == "/api/clip/save":
                key = str(data.get("key", ""))
                if not re.fullmatch(KEY, key) or not (root / key / "track.json").is_file():
                    raise ValueError("Выберите песню из каталога.")
                if data.get("permission") is not True:
                    raise ValueError("Подтвердите разрешение на скачивание и использование видео.")
                source = clip_source(str(data.get("url", "")))
                replace = data.get("replace") is True
                self.json({"job": self.server.jobs.start(lambda job: save_clip(job, root, key, source, replace))}, 202)
            elif path == "/api/youtube/search":
                query = str(data.get("query") or "").strip()
                if not 2 <= len(query) <= 150 or any(ord(char) < 32 for char in query):
                    raise ValueError("Enter a song or artist name from 2 to 150 characters.")
                self.json({"job": self.server.jobs.start(lambda job: search_youtube(job, root, query))}, 202)
            elif path == "/api/youtube/clip":
                title, artist = (str(data.get(name) or "").strip() for name in ("title", "artist"))
                duration = float(data.get("duration") or 0)
                if not (0 < len(title) <= 250 and 0 < len(artist) <= 250 and 0 <= duration <= 900):
                    raise ValueError("A song title and artist are required to find a music video.")
                action = lambda job: find_video_clip(job, root, title, artist, duration)
                self.json({"job": self.server.jobs.start(action)}, 202)
            elif path == "/api/youtube":
                if data.get("permission") is not True:
                    raise ValueError("Confirm that downloading this clip is permitted.")
                ident = youtube_id(str(data.get("url", "")))
                self.json({"job": self.server.jobs.start(lambda job: fetch_audio(job, root, ident))}, 202)
            elif path == "/api/separate":
                key, device = str(data.get("key", "")), data.get("device")
                if not re.fullmatch(KEY, key) or device not in ("auto", "cpu", "cuda", "directml", "mps"):
                    raise ValueError("Invalid track or device.")
                self.json({"job": self.server.jobs.start(lambda job: separate(job, root, key, device))}, 202)
            elif path == "/api/cancel":
                job = self.server.jobs.entries.get(str(data.get("job", "")))
                if job:
                    job.stop.set()
                self.json({"ok": True})
            elif path == "/api/lyrics":
                title, artist = (str(data.get(name, "")).strip() for name in ("title", "artist"))
                duration = float(data.get("duration", 0))
                if not (title and artist and 1 <= duration <= 900):
                    raise ValueError("Enter the track title and artist after loading the audio.")
                self.json(fetch_lyrics(title[:250], artist[:250], duration))
            else:
                self.json({"error": "Not found."}, 404)
        except (ValueError, KeyError, TypeError) as error:
            self.json({"error": str(error)}, 400)
        except (OSError, RuntimeError) as error:
            self.json({"error": str(error)}, 500)

    def upload_scene(self):
        suffix = self.headers.get("X-Extension", "").lower()
        if suffix not in (".png", ".jpg", ".jpeg", ".webp", ".mp4", ".webm"):
            raise ValueError("Choose a JPG, PNG, WebP, MP4 or WebM file.")
        is_video = suffix in (".mp4", ".webm")
        remaining = self.length(512 * 1024**2 if is_video else MAX_IMAGE)
        folder = self.server.cache / "scene-assets"
        folder.mkdir(exist_ok=True)
        digest = sha256()
        with TemporaryDirectory(dir=folder) as temp:
            staged = Path(temp) / ("upload" + suffix)
            with staged.open("wb") as stream:
                while remaining:
                    chunk = self.rfile.read(min(remaining, 1024**2))
                    if not chunk:
                        raise ValueError("Incomplete upload.")
                    digest.update(chunk)
                    stream.write(chunk)
                    remaining -= len(chunk)
            with staged.open("rb") as stream:
                header = stream.read(12)
            valid = {
                ".png": header.startswith(b"\x89PNG\r\n\x1a\n"),
                ".jpg": header.startswith(b"\xff\xd8\xff"),
                ".jpeg": header.startswith(b"\xff\xd8\xff"),
                ".webp": header[:4] == b"RIFF" and header[8:12] == b"WEBP",
                ".mp4": header[4:8] == b"ftyp",
                ".webm": header.startswith(b"\x1a\x45\xdf\xa3"),
            }
            if not valid[suffix]:
                raise ValueError("Invalid media file.")
            name = digest.hexdigest() + suffix
            if not (folder / name).is_file():
                staged.replace(folder / name)
        self.json({"url": "/scene/" + name,
                   "duration":self.scene_duration(folder/name) if is_video else None})

    @staticmethod
    def scene_duration(file):
        ffprobe = program("ffprobe")
        if not ffprobe or not file.is_file():
            return None
        try:
            result = subprocess.run(
                [ffprobe,"-v","error","-protocol_whitelist","file","-format_whitelist","mov,matroska,webm",
                 "-select_streams","v:0","-show_entries","format=duration:stream=codec_type",
                 "-of","json",str(file)],
                check=True,capture_output=True,timeout=4,creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            data = json.loads(result.stdout)
            duration = float(data["format"]["duration"])
            if data.get("streams") and math.isfinite(duration) and duration > 0:
                return duration
        except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
            pass
        return None

    def upload(self):
        suffix = self.headers.get("X-Extension", "").lower()
        if suffix not in MEDIA:
            raise ValueError("Unsupported media type.")
        remaining = self.length(LIMIT)
        digest = sha256()
        staged = None
        try:
            with NamedTemporaryFile(dir=self.server.cache, delete=False) as stream:
                staged = Path(stream.name)
                while remaining:
                    block = self.rfile.read(min(remaining, 128 * 1024))
                    if not block:
                        raise ValueError("Upload interrupted.")
                    stream.write(block)
                    digest.update(block)
                    remaining -= len(block)
            key = "file-" + digest.hexdigest()
            folder = self.server.cache / key
            folder.mkdir(exist_ok=True)
            target = next(folder.glob("original.*"), folder / ("original" + suffix))
            try:
                staged.rename(target)
            except FileExistsError:
                pass
            filename = self.headers.get("X-Track-Title", "")
            if filename and not (folder / "track.json").is_file():
                from urllib.parse import unquote
                info = {"title": unquote(filename)[:250], "artist": ""}
                info.update(local_tags(target))
                (folder / "track.json").write_text(json.dumps(info), encoding="utf-8")
            self.json({"key": key, "audio": f"/media/{key}/{target.name}"})
        finally:
            if staged:
                staged.unlink(missing_ok=True)

    def upload_pack(self):
        remaining = self.length(MAX_PACK)
        digest = sha256()
        staged = None
        try:
            with NamedTemporaryFile(dir=self.server.cache, suffix=".zip", delete=False) as stream:
                staged = Path(stream.name)
                while remaining:
                    block = self.rfile.read(min(remaining, 1024 * 1024))
                    if not block:
                        raise ValueError("The ZIP upload was interrupted.")
                    stream.write(block)
                    digest.update(block)
                    remaining -= len(block)
            self.json(import_pack(Job(), self.server.cache, staged, digest.hexdigest()))
        finally:
            if staged:
                staged.unlink(missing_ok=True)

    def upload_song_asset(self, key, asset):
        folder = self.server.cache / key
        if not (folder / "track.json").is_file():
            raise ValueError("Сначала сохраните песню в каталоге.")
        remaining = self.length(512 * 1024**2 if asset == "video.mp4" else 1024**2)
        staged = None
        try:
            with NamedTemporaryFile(dir=folder, delete=False) as stream:
                staged = Path(stream.name)
                while remaining:
                    block = self.rfile.read(min(remaining, 1024 * 1024))
                    if not block:
                        raise ValueError("Загрузка файла прервалась.")
                    stream.write(block)
                    remaining -= len(block)
            if asset == "video.mp4":
                with staged.open("rb") as stream:
                    if stream.read(8)[4:] != b"ftyp":
                        raise ValueError("Для сохранения клипа в паке нужен файл MP4.")
            elif not re.search(r"\[\d{1,3}:\d{2}", staged.read_text(encoding="utf-8-sig")):
                raise ValueError("В LRC не найдены таймкоды.")
            staged.replace(folder / asset)
            self.json({"url": f"/media/{key}/{asset}"})
        finally:
            if staged:
                staged.unlink(missing_ok=True)


def main():
    # Initialize the numerical runtime before the Windows host starts its
    # blocking stdin reader. Late DLL initialization can stall the first mix.
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    try:
        import numpy
    except ImportError:
        pass  # The demo and plain stereo player also work without NumPy.
    parser = argparse.ArgumentParser(description="Any Karaoke Locally (AKL)")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--stop-on-stdin", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    default_cache = base / "RRM Karaoke" / "cache"
    if sys.platform == "darwin":
        default_cache = Path.home() / "Library" / "Application Support" / "Any Karaoke Locally" / "cache"
    with Server(Path(os.environ.get("AKL_CACHE_DIR", default_cache)), args.port) as server:
        if args.stop_on_stdin:
            def wait_for_host():
                sys.stdin.readline()
                server.shutdown()
            Thread(target=wait_for_host, daemon=True).start()
        print(server.origin, flush=True)
        if not args.no_browser:
            webbrowser.open(server.origin)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.jobs.close()
            server.mix.close()


if __name__ == "__main__":
    main()
