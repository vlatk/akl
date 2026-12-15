"""Network-backed search and optional component updates."""
from base64 import b64encode
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

from .covers import download, release_images, square
from .media import VIDEO_ID, cuda_available_to_app, match_text, mps_available, process, program, search_youtube, youtube_id, youtube_runtime
from .releases import install_release, release_info
from .mdx import directml_adapters, directml_config

ROOT = Path(__file__).resolve().parents[1]


def get(url, params=None, limit=2_000_000):
    if params:
        url += "?" + urlencode(params)
    with urlopen(Request(url, headers={"User-Agent": "Any-Karaoke-Locally/0.1"}), timeout=12) as response:
        body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError("Provider response is too large.")
    return body.decode("utf-8-sig")


UNISON = "https://unison.betterlyrics.org"


def unison_link(raw):
    """Resolve a YouTube video or a public Unison song/variant link."""
    address = urlsplit(raw)
    if address.scheme == "https" and address.netloc == "unison.betterlyrics.org":
        match = re.fullmatch(r"/song/([A-Za-z0-9_-]{11})/?",address.path)
        if not match:
            raise ValueError("Paste a Unison song link or a YouTube video link.")
        variant = parse_qs(address.query).get("variantId",[""])[0]
        if variant and not re.fullmatch(r"[1-9]\d{0,14}",variant):
            raise ValueError("Invalid Unison variant ID.")
        return match[1], variant
    return youtube_id(raw), ""


def unison_results(title, artist, duration, video="", link=""):
    variant = ""
    if link:
        video, variant = unison_link(link)

    def request(path, params=None):
        response = json.loads(get(UNISON+path,params))
        return response.get("data") if response.get("success") else None

    def candidates(hits):
        rows = []
        seen = set()
        for hit in hits:
            text = hit.get("lyrics")
            fmt = hit.get("format")
            if not isinstance(text,str) or not text or text in seen or fmt not in ("ttml","lrc"):
                continue
            seen.add(text)
            rows.append({("ttml" if fmt=="ttml" else "text"):text,
                         "provider":"Unison", "title":hit.get("song"), "artist":hit.get("artist"),
                         "album":hit.get("album"), "language":hit.get("language"), "variant":hit.get("id")})
        return rows

    if variant:
        hit = request("/lyrics/"+variant)
        if hit and hit.get("videoId") == video:
            return candidates([hit])
        return []

    def versions(ident):
        try:
            hits = request("/lyrics/variants/"+ident,{"limit":8})
        except HTTPError as exc:
            if exc.code != 404:
                raise
            return []
        return candidates(hits) if isinstance(hits,list) else []

    if VIDEO_ID.fullmatch(video):
        rows = versions(video)
        if rows or link:
            return rows
    if not (title and artist):
        return []
    args = {"song":title,"artist":artist}
    
    hit = request("/lyrics",args)
    if not hit:
        return []
    matched = hit.get("videoId","")
    if VIDEO_ID.fullmatch(matched) and matched != video:
        alternate = versions(matched)
        if alternate:
            return alternate
    return candidates([hit])


def query_pairs(title, artist):
    primary = re.split(r"\s+(?:feat(?:uring)?|ft)\.?\s+",artist,1,flags=re.I)[0].strip()
    parts = re.split(r"\s+[-–—|]\s+",title)
    return list(dict.fromkeys([(title,artist), (parts[-1],primary), (title,primary),
                               (parts[0],primary)]))


def lyric_candidates(provider, title, artist, duration, video="", link=""):
    for index,(song,name) in enumerate(query_pairs(title,artist)):
        rows = provider_results(provider,song,name,duration,video if not index else "",link)
        if rows or link:
            return rows
    return []


def provider_results(provider, title, artist, duration, video="", link=""):
    params = {"title": title, "artist": artist}
    if duration > 0:
        params["duration"] = round(duration)
    try:
        if provider == "lrcmux":
            result = json.loads(get("https://api.lrcmux.dev/get",params | {"level":"word","format":"json"}))
            def stamp(ms):
                return f"{ms//60000}:{ms//1000%60:02}.{ms%1000:03}"
            def sanitize(text):
                return re.sub(r"[\[\]<>\r\n]", " ", text)
            rows = []
            for line in result.get("lines", []):
                start = line.get("start")
                if type(start) is not int or start < 0:
                    continue
                text = sanitize(line.get("text") or "")
                words = [w for w in line.get("words",[]) if type(w.get("start")) is int and w["start"]>=0]
                pieces = []
                for w in words:
                    end = w.get("end")
                    tail = "<"+stamp(end)+">" if type(end) is int and end>w["start"] else ""
                    pieces.append("<"+stamp(w["start"])+">"+sanitize(w.get("text",""))+tail)
                rows.append("["+stamp(start)+"]"+(" ".join(pieces) if pieces else text))
                end = line.get("end")
                if not pieces and text and type(end) is int and end>start:
                    rows.append("["+stamp(end)+"]")
            track = result.get("track",{})
            return [dict(text="\n".join(rows),provider="lrcmux",title=track.get("title"),
                         artist=track.get("artist"),album=track.get("album"),duration=track.get("duration"))] if rows else []
        if provider == "lrcred":
            hits = json.loads(get("https://lrc.red/search.json", {"q":title})).get("hits",[])
            names = [(match_text(hit.get("artist","")), hit) for hit in hits
                     if match_text(hit.get("title","")) == match_text(title)]
            picks = [hit for name,hit in names if not artist or name == match_text(artist)]
            if duration > 0:
                picks.sort(key=lambda hit: abs(float(hit.get("duration") or 0)-duration))
            results = []
            for hit in picks[:3]:
                isrc = hit.get("isrc","")
                if not re.fullmatch(r"[A-Z0-9]{12}",isrc):
                    continue
                try:
                    lyrics = get("https://lrc.red/s/"+isrc+".lrc")
                except HTTPError as exc:
                    if exc.code == 404:
                        continue
                    raise
                if lyrics.startswith("["):
                    results.append(dict(text="[by:lrc.red]\n"+lyrics, provider="lrc.red",
                                        title=hit["title"],artist=hit["artist"],album=hit.get("album"),
                                        duration=hit.get("duration")))
            return results
        if provider == "lrclib":
            hits = json.loads(get("https://lrclib.net/api/search", {
                "track_name": title, **({"artist_name": artist} if artist else {})
            }))
            unique = set()
            results = []
            if duration > 0:
                hits.sort(key=lambda hit: abs(float(hit.get("duration") or 0) - duration))
            for hit in hits:
                text = hit.get("syncedLyrics")
                if not text or text in unique:
                    continue
                unique.add(text)
                results.append(dict(text=text, provider="LRCLIB", title=hit["trackName"],
                                    artist=hit["artistName"], album=hit.get("albumName"),
                                    duration=hit.get("duration")))
            return results[:12]
        if provider == "unison":
            return unison_results(title,artist,duration,video,link)
        if provider == "lyricsplus":
            # A local instance or an HTTPS instance explicitly configured by the operator.
            base = os.environ.get("AKL_LYRICSPLUS_URL", "https://lyricsplus.binimum.org").rstrip("/")
            ttml = get(base + "/v1/ttml/get", params)
            if not ttml.lstrip().startswith("<"):
                hit = json.loads(ttml)
                ttml = hit.get("ttml", "")
            return [dict(ttml=ttml, provider="LyricsPlus", title=title, artist=artist)] if ttml else []
    except HTTPError as exc:
        if exc.code == 404:
            return []
        raise ValueError(f"{provider}: HTTP {exc.code}") from exc
    except (URLError, TimeoutError) as exc:
        raise ValueError(f"{provider}: connection failed.") from exc
    raise ValueError("Unknown lyrics provider.")


def artwork_candidates(title, artist, video=''):
    for song,name in query_pairs(title,artist):
        rows = artwork_lookup(song,name)
        if rows:
            return rows
    if VIDEO_ID.fullmatch(video):
        try:
            image = square(download(f"https://i.ytimg.com/vi/{video}/hqdefault.jpg"))
            return [b64encode(image).decode("ascii")]
        except (OSError,ValueError):
            pass
    return []


def artwork_lookup(title, artist):
    if not title.strip():
        raise ValueError("Enter a song title.")
    urls = []
    try:
        catalog = json.loads(get("https://itunes.apple.com/search",
                                 {"term":artist+" "+title,"entity":"song","limit":15}))
        for track in catalog.get("results",[]):
            image = track.get("artworkUrl100")
            if (image and match_text(title) in match_text(track.get("trackName",""))
                    and (not artist or match_text(artist) in match_text(track.get("artistName","")))):
                urls.append(image.replace("/100x100bb.jpg","/500x500bb.jpg"))
    except (OSError, ValueError):
        pass
    results = []
    for url in list(dict.fromkeys(urls))[:5]:
        try:
            jpeg = b64encode(square(download(url))).decode("ascii")
            if jpeg not in results:
                results.append(jpeg)
        except (OSError, ValueError):
            continue
        if len(results) >= 3:
            break
    if not results:
        try:
            for url in release_images(title, artist):
                try:
                    results.append(b64encode(square(download(url))).decode("ascii"))
                except (OSError, ValueError):
                    continue
        except (OSError, ValueError):
            pass
    return results


def playlist_source(url):
    address = urlsplit(url)
    if address.scheme == "https" and address.netloc == "open.spotify.com":
        match = re.fullmatch(r"/(?:intl-[a-zA-Z-]+/)?playlist/([A-Za-z0-9]{22})/?", address.path)
        if match:
            return "spotify", match[1]
    if address.scheme == "https" and address.netloc in (
            "www.youtube.com", "youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"):
        ident = parse_qs(address.query).get("list", [""])[0]
        if re.fullmatch(r"[a-zA-Z0-9_-]{10,100}", ident):
            return "youtube", ident
    raise ValueError("Use a public Spotify or YouTube playlist link.")


def import_playlist(job, cache, source, ident, limit):
    if source == "youtube":
        exe = program("yt-dlp")
        if not exe:
            raise ValueError("Install yt-dlp from Settings.")
        from tempfile import TemporaryDirectory
        with TemporaryDirectory(dir=cache) as temp:
            folder = Path(temp)
            output = folder / "playlist.json"
            with output.open("wb") as stream:
                process(job, [exe,"--ignore-config","--flat-playlist","--skip-download",
                              "--playlist-end",str(limit),"--dump-single-json","--socket-timeout","10",
                              *youtube_runtime(),"--", "https://www.youtube.com/playlist?list="+ident],
                        folder,"YouTube playlist",seconds=90,output=stream)
            entries = json.loads(output.read_text(encoding="utf-8")).get("entries", [])
        return {"tracks": [{"id":row["id"], "title":row.get("title") or row["id"]}
                           for row in entries if row and VIDEO_ID.fullmatch(row.get("id",""))], "skipped":[]}
    job.stage("Spotify playlist")
    page = get("https://open.spotify.com/embed/playlist/" + ident)
    match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>',page,re.S)
    if not match:
        raise ValueError("Spotify did not return a public playlist.")
    data = json.loads(match[1])["props"]["pageProps"]["state"]["data"]["entity"]
    entries = data.get("trackList") or []
    if not entries:
        raise ValueError("Spotify did not return any public tracks.")
    tracks, skipped = [], []
    for index, row in enumerate(entries[:limit],1):
        job.check()
        title, artist = row.get("title",""), row.get("subtitle","")
        label = " — ".join((artist,title))
        job.context = {"song":index,"total":min(limit,len(entries)),"songTitle":label}
        try:
            hits = search_youtube(job,cache,label)["tracks"]
        except (RuntimeError, ValueError):
            skipped.append(label)
            continue
        length = (row.get("duration") or 0)/1000
        expected = match_text(title)
        tokens = [match_text(value) for value in artist.split(",") if value.strip()]
        hit = next((hit for hit in hits if expected and expected in match_text(hit["raw_title"])
                    and tokens and any(token in match_text(hit["raw_title"]+" "+hit["channel"]) for token in tokens)
                    and hit.get("duration") and abs(hit["duration"]-length)<=6),None)
        if hit:
            tracks.append({"id":hit["id"],"title":label})
        else:
            skipped.append(label)
    return {"tracks":tracks,"skipped":skipped,"publicPreview":True}


def updates_status():
    directml = directml_config()
    items = [("DirectML · GPU "+str(directml["adapter"])) if directml else "DirectML · install and verify GPU",
             "NVIDIA CUDA · " + ("ready" if cuda_available_to_app() else "unavailable")]
    if sys.platform == "darwin":
        items = ["Metal (MPS) - ready" if mps_available() else "CPU separation"]
    for name in ("yt-dlp", "ffmpeg"):
        exe = program(name)
        if not exe:
            items.append(name + " · missing")
            continue
        result = subprocess.run([exe, "--version" if name=="yt-dlp" else "-version"],
                                capture_output=True,text=True,timeout=6,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        items.append(name + " · " + (result.stdout.splitlines() or ["unknown version"])[0])
    try:
        release=json.loads(get("https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"))
        items.append("yt-dlp GitHub · "+release["tag_name"])
    except (OSError, ValueError, KeyError):
        items.append("yt-dlp GitHub · unavailable")
    if sys.platform == "darwin":
        return {"items":items, "adapters":[], "app":{"state":"unconfigured"}}
    try:
        app = release_info(lambda url:json.loads(get(url)))
    except (OSError,ValueError,KeyError) as error:
        app = {"state":"error","message":str(error)}
    return {"items":items,"adapters":directml_adapters(),
            "app":{k:v for k,v in app.items() if k not in ("digest","url")}}


def install_update(job, kind, adapter=0):
    if sys.platform == "darwin":
        raise ValueError("Use Components in the macOS window to manage the runtime.")
    if kind == "app":
        return install_release(job,release_info(lambda url:json.loads(get(url))))
    from tempfile import TemporaryDirectory
    module, flags = {
        "tools":("tools.setup_youtube",["--update"]),
        "cuda":("tools.setup_nvidia",[]),
        "directml":("tools.setup_directml",["--adapter",str(adapter)]),
    }[kind]
    with TemporaryDirectory() as temp:
        process(job,[sys.executable,"-E","-s","-X","utf8","-m",module,*flags],
                ROOT,"Installing "+kind,log_name=str(Path(temp)/"update.log"))
    return {"installed":kind}
