from io import BytesIO
import os
from pathlib import Path
from hashlib import sha256
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import json
import subprocess
import wave
from zipfile import ZipFile

from karaoke.__main__ import Handler
from karaoke.covers import find_cover, cover_info, square
from karaoke.mix import header, measure, prepare
from karaoke.media import Job, clip_title, find_video_clip, track_labels, youtube_id, program
from karaoke.online import unison_results
from karaoke.packs import STEMS, import_pack, write_pack
from karaoke.releases import ARCHIVE, BUNDLE, REQUIRED, install_release, release_info


class Connection:
    def __init__(self, request):
        self.input = BytesIO(request)
        self.output = BytesIO()

    def settimeout(self, value):
        pass

    def makefile(self, mode, buffering=-1):
        return self.input

    def sendall(self, value):
        self.output.write(value)


def test_request(cache, line, headers=None, value=b"", jobs=None):
    host = "127.0.0.1:8000"
    params = {"Host": host} | (headers or {})
    message = line + " HTTP/1.1\r\n" + "".join(f"{key}: {val}\r\n" for key, val in params.items()) + "\r\n"
    connection = Connection(message.encode("ascii") + value)
    server = SimpleNamespace(cache=cache, host=host, origin="http://" + host, jobs=jobs)
    Handler(connection, ("127.0.0.1", 1), server)
    head, body = connection.output.getvalue().split(b"\r\n\r\n", 1)
    return int(head.split()[1]), head, body


def verify_release_installation(cache):
    root = cache / "old-akl"
    root.mkdir()
    existing = root / "Start-Desktop.cmd"
    existing.write_bytes(b"old")
    downloaded = BytesIO()
    with ZipFile(downloaded,"w") as archive:
        for path in REQUIRED:
            archive.writestr(f"{BUNDLE}/{path}",b"test")
    content = downloaded.getvalue()
    url = f"https://github.com/Test/AKL/releases/download/v1.0.0/{ARCHIVE}"
    result = {"tag_name":"v1.0.0","assets":[{
        "name":ARCHIVE,"size":len(content),"browser_download_url":url,
        "digest":"sha256:"+sha256(content).hexdigest(),
    }]}
    with patch.dict(os.environ,{"AKL_RELEASE_REPO":"Test/AKL"}):
        release = release_info(lambda _url:result)
    class Download(BytesIO):
        def geturl(self):
            return url
    with patch("karaoke.releases.urlopen",return_value=Download(content)):
        try:
            install_release(Job(),release | {"digest":"0"*64},root)
        except ValueError as error:
            assert "checksum" in str(error)
        else:
            raise AssertionError("Mismatched release checksum was accepted.")
    assert not (cache/"AKL-1.0.0").exists()
    with patch("karaoke.releases.urlopen",return_value=Download(content)):
        installed = install_release(Job(),release,root)
    assert existing.read_bytes()==b"old" and Path(installed["launcher"]).read_bytes()==b"test"


def verify_unison_variants():
    video = "Z8MzRfVCRPA"
    first = {"id":14601,"videoId":video,"song":"Demo","artist":"Example",
             "format":"lrc","lyrics":"[00:00.800]a whole line"}
    second = first | {"id":14602,"lyrics":"[00:00.800]<00:00.800>a <00:01.200>whole line"}

    def fake_get(url,params=None):
        hits = {
            f"/lyrics/variants/{video}":[first,second],
            "/lyrics/14602":second,
        }
        path = url.removeprefix("https://unison.betterlyrics.org")
        return json.dumps({"success":True,"data":hits[path]})

    with patch("karaoke.online.get",side_effect=fake_get):
        results = unison_results("","",0,link=f"https://youtu.be/{video}")
        assert [row["variant"] for row in results]==[14601,14602]
        chosen = unison_results("","",0,link=f"https://unison.betterlyrics.org/song/{video}?variantId=14602")
        assert chosen==[results[1]]


def verify_mix(cache, ffmpeg):
    import numpy as np
    verify_release_installation(cache)
    verify_unison_variants()
    random = np.random.default_rng(42)
    stereo = random.normal(0, 2000, (176400, 4)).astype("<i2")
    song = np.column_stack((stereo[:, :2]+stereo[:, 2:], stereo))
    for lag in (-500, 0, 1105):
        test = song.copy()
        test[:,2:] = np.roll(song[:,2:], lag, axis=0)
        assert measure(test) == lag
    assert measure(np.zeros_like(song)) == 0
    # Simulate the untagged MP3 output of the previous Demucs encoder.
    inputs = []
    for idx, name in enumerate(("original", "instrumental", "vocals")):
        audio = cache / (name + ".wav")
        with wave.open(str(audio), "wb") as stream:
            stream.setparams((2, 2, 44100, 0, "NONE", "NONE"))
            stream.writeframes(song[:,2*idx:2*idx+2].tobytes())
        if idx:
            mp3 = audio.with_suffix(".mp3")
            subprocess.run([ffmpeg, "-v", "error", "-i", str(audio), "-b:a", "192k",
                            "-write_xing", "0", str(mp3)], check=True)
            audio = mp3
        inputs.append(audio)
    output = cache / "test-mix.wav"
    assert prepare(inputs, output) == 1105
    pcm = np.fromfile(output, dtype="<i2", offset=len(header(0))).reshape(-1,6)
    assert pcm.shape == song.shape and measure(pcm) == 0
    assert np.abs(pcm).max() < 32767
    print("Stereo PCM: untagged MP3 lag 1105 -> 0 samples, original duration preserved.")


def verify():
    assert track_labels("Artist - Title [OFFICIAL VIDEO] (4K)") == {"title": "Title", "artist": "Artist"}
    assert track_labels("Artist—Title (Live) [Official Audio]") == {"title": "Title (Live)", "artist": "Artist"}
    assert track_labels("Song (2020 Remix)", channel="Example - Topic") == {"title": "Song (2020 Remix)", "artist": "Example"}
    assert track_labels("Artist - Lyrics") == {"title": "Lyrics", "artist": "Artist"}
    assert track_labels("Artist - Title", "Correct Artist", track="Long - Title") == {"title": "Long - Title", "artist": "Correct Artist"}
    for tag in ("Official Music Video", "Vídeo Oficial", "Официальный клип", "Clip Officiel", "Resmî Video Klip", "公式MV"):
        assert clip_title(f"Artist – Song ({tag})")
        assert track_labels(f"Artist – Song ({tag})") == {"title": "Song", "artist": "Artist"}
    assert track_labels("Artist – Song Clip Officiel") == {"title": "Song", "artist": "Artist"}
    assert not clip_title("Artist – Song (Lyric Video)")
    code = "dQw4w9WgXcQ"
    assert youtube_id("https://www.youtube.com/watch?v=" + code) == code
    assert youtube_id("https://youtu.be/" + code) == code
    for invalid in ("https://youtube.com.evil.example/watch?v=" + code, "https://youtube.com/playlist?list=123",
                    "https://youtube.com:8080/watch?v=" + code):
        try:
            youtube_id(invalid)
        except ValueError:
            pass
        else:
            raise AssertionError(invalid)
    with TemporaryDirectory() as temp:
        cache = Path(temp)
        status, _, _ = test_request(cache, "GET /", {"Host": "outside.example"})
        assert status == 403
        status, headers, body = test_request(cache, "GET /demo.wav", {"Range": "bytes=0-43"})
        assert status == 206 and b"Content-Range: bytes 0-43/" in headers
        assert len(body) == 44 and body.startswith(b"RIFF")
        assert test_request(cache, "GET /demo.wav", {"Range": "bytes=-0"})[0] == 416
        assert test_request(cache, "GET /stage")[0] == 200
        assert test_request(cache, "GET /harbor.jpg")[2].startswith(b"\xff\xd8")
        session = b'{"queue":["demo"],"name":"test","pack":[]}'
        headers = {"Origin": "http://127.0.0.1:8000", "X-Karaoke": "1", "Content-Length": str(len(session))}
        assert test_request(cache, "POST /api/session", headers, session)[0] == 200
        assert json.loads(test_request(cache, "GET /api/session")[2]) == json.loads(session)
        assert test_request(cache, "POST /api/session", {}, session)[0] == 403
        assert test_request(cache, "POST /api/upload", {"Origin": "http://other.example"})[0] == 403
        media = Path("karaoke/web/demo.wav").read_bytes()
        upload = {"Origin": "http://127.0.0.1:8000", "X-Karaoke": "1", "X-Extension": ".wav",
                  "X-Track-Title": "Test%20Track", "Content-Length": str(len(media))}
        status, _, body = test_request(cache, "POST /api/upload", upload, media)
        assert status == 200
        asset = json.loads(body)["audio"]
        assert test_request(cache, "GET " + asset, {"Range": "bytes=0-3"})[2] == b"RIFF"
        status, _, library = test_request(cache, "GET /api/library")
        assert json.loads(library)[0]["title"] == "Test Track"
        meta = cache / json.loads(body)["key"] / "track.json"
        art = Path("karaoke/web/harbor.jpg").read_bytes()
        cover_path = "/api/cover/" + meta.parent.name + "/file"
        status, _, reply = test_request(cache, "POST " + cover_path, upload | {"Content-Length":str(len(art))}, art)
        assert status == 200
        url = json.loads(reply)["cover"]
        assert test_request(cache, "GET " + url)[2].startswith(b"\xff\xd8\xff")
        status, _, _ = test_request(cache, "POST " + cover_path, upload | {"Content-Length":"3"}, b"bad")
        assert status == 400
        with patch("karaoke.covers.download", side_effect=AssertionError("Manual image replaced")):
            assert find_cover(meta.parent, {})["cover"] == url
        fake = cache / ("yt-" + code)
        fake.mkdir()
        with patch("karaoke.covers.download", return_value=art) as get:
            assert find_cover(fake, {})["cover"]
            get.assert_called_once_with(f"https://i.ytimg.com/vi/{code}/maxresdefault.jpg")
        response = {"recordings":[{"title":"Test song","artist-credit":[{"name":"Artist"}],
                     "releases":[{"id":"11111111-2222-3333-4444-555555555555"}]}]}
        with patch("karaoke.covers.download", side_effect=[json.dumps(response).encode(),art]) as get:
            assert find_cover(fake, {"title":"Test song","artist":"Artist"}, "album")["cover"]
            assert get.call_args.args[0].endswith("/front-500")
        meta.write_text(json.dumps({"title": "Artist – Song (Acoustic) [Official Music Video]"}), encoding="utf-8")
        _, _, library = test_request(cache, "GET /api/library")
        assert [(track["title"], track["artist"]) for track in json.loads(library)] == [("Song (Acoustic)", "Artist")]
        assert test_request(cache, "POST /api/upload", upload, media)[2] == body
        def fake_process(job, command, folder, phase, seconds, output):
            assert command[-2:] == ["--", "ytsearch8:Song & artist"]
            assert "--skip-download" in command
            data = {"id": code, "title": "Artist - Test song [Official Video]", "channel": "Artist", "duration": 201}
            output.write(json.dumps({"entries": [data, data, None, {"id": "invalid"}]}).encode())
        def fake_start(action):
            result = action(Job())
            assert result == {"tracks": [{"id": code, "title": "Test song", "artist": "Artist",
                                          "raw_title": "Artist - Test song [Official Video]", "channel": "Artist", "is_clip": True,
                                          "duration": 201}]}
            return "search-job"
        query = b'{"query":"Song & artist"}'
        search_headers = {"Origin": "http://127.0.0.1:8000", "X-Karaoke": "1", "Content-Length": str(len(query))}
        with patch("karaoke.media.program", side_effect=lambda name: name if name == "yt-dlp" else None), \
             patch("karaoke.media.process", side_effect=fake_process):
            status, _, body = test_request(cache, "POST /api/youtube/search", search_headers, query,
                                           SimpleNamespace(start=fake_start))
            assert status == 202 and json.loads(body)["job"] == "search-job"
        candidate = {"id": code, "title": "Test song", "artist": "Ártist", "duration": 201, "is_clip": True}
        with patch("karaoke.media.search_youtube", return_value={"tracks": [candidate]}):
            assert find_video_clip(Job(), cache, "Test song", "Artist", 202)["clip"] == candidate
            assert find_video_clip(Job(), cache, "Test song", "Artist", 400)["clip"] is None
            assert find_video_clip(Job(), cache, "Test song (Remix)", "Artist", 202)["clip"] is None
        for name in ("demo", "demo-vocals", "demo-instrumental"):
            with wave.open("karaoke/web/" + name + ".wav") as wav:
                assert wav.getnframes() == 529200
                assert wav.getframerate() == 44100
        source = cache / "pack-fixture"
        source.mkdir()
        (source / "original.wav").write_bytes(media)
        (source / "lyrics.lrc").write_bytes(Path("karaoke/web/demo.lrc").read_bytes())
        ffmpeg = program("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("Run Setup-YouTube.cmd for the playable pack test.")
        verify_mix(cache, ffmpeg)
        for stem in ("instrumental", "vocals"):
            subprocess.run([ffmpeg, "-v", "error", "-i", f"karaoke/web/demo-{stem}.wav",
                            str(source / (stem + ".mp3"))], check=True)
        subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=15:d=12",
                        "-c:v", "libx264", str(source / "video.mp4")], check=True)
        from io import BytesIO as Response
        from karaoke.media import fetch_amll
        songs = dict(metadata=[["musicName",["Test"]],["artists",["Band"]]],rawLyricFile="123.ttml")
        with patch("karaoke.media.urlopen", side_effect=[Response(json.dumps(songs).encode()),Response(b"<tt/>")]) as net:
            assert fetch_amll("Test", "Band", 12)["provider"] == "AMLL"
            assert net.call_args.args[0].endswith("/raw-lyrics/123.ttml")
        with patch("karaoke.media.urlopen", return_value=Response(b"<tt/>")) as net:
            fetch_amll("", "", 0, "https://open.spotify.com/track/" + "a"*22)
            assert "/spotify-lyrics/" in net.call_args.args[0]
        from karaoke.packs import clip_source, process as real_process
        assert clip_source("https://dai.ly/x1234") == "https://www.dailymotion.com/video/x1234"
        def download_fixture(job, cmd, folder, *args, **kwargs):
            if cmd[0] == program("yt-dlp"):
                assert cmd[-1] == "https://vimeo.com/123"
                subprocess.run([ffmpeg, "-v", "error", "-i", str(source / "video.mp4"),
                                "-i", str(source / "original.wav"), "-c:v", "copy",
                                str(folder / "source.mp4")], check=True)
            else:
                real_process(job, cmd, folder, *args, **kwargs)
        def clip_post(permission=True, url="https://player.vimeo.com/video/123"):
            payload = json.dumps(dict(key=meta.parent.name, permission=permission, url=url)).encode()
            return test_request(cache, "POST /api/clip/save",
                                headers | {"Content-Length":str(len(payload))}, payload,
                                SimpleNamespace(start=lambda fn: fn(Job())["url"]))[0]
        with patch("karaoke.packs.process", side_effect=download_fixture):
            assert clip_post(False) == 400
            assert clip_post(url="https://vimeo.com.example/123") == 400
            assert clip_post() == 202
            assert clip_post() == 400
        streams = subprocess.check_output([program("ffprobe"), "-v", "error", "-show_entries",
                                           "stream=codec_name", "-of", "csv=p=0", str(meta.parent / "video.mp4")])
        assert streams.split() == [b"h264", b"aac"]
        archive = cache / "portable.zip"
        write_pack(Job(), archive, "Demo", [(source, "original.wav", {"title": "Song", "artist": "Artist"})])
        destination = cache / "destination"
        destination.mkdir()
        digest = sha256(archive.read_bytes()).hexdigest()
        assert import_pack(Job(), destination, archive, digest)["imported"] == 1
        assert import_pack(Job(), destination, archive, digest)["imported"] == 0
        track = next(destination.iterdir())
        assert (track / "video.mp4").read_bytes() == (source / "video.mp4").read_bytes()
        from zipfile import ZipFile
        from karaoke.packs import build_pack
        portrait = cache / "portrait.mp4"
        subprocess.run([ffmpeg,"-v","error","-f","lavfi","-i","color=c=red:s=180x320:r=15:d=12",
                        "-c:v","libx264",str(portrait)],check=True)
        def custom_clip(job,root,url,path):
            assert url == "https://vimeo.com/123"
            path.write_bytes(portrait.read_bytes())
        with patch("karaoke.packs.fetch_video",side_effect=custom_clip):
            result = build_pack(Job(),destination,[track.name],"Alternate","cpu",{track.name:"https://vimeo.com/123"})
        assert not result["failures"], result
        with ZipFile(destination / "pack-exports" / result["pack"].split("/")[-1]) as exported:
            assert exported.read("songs/001/video.mp4") == portrait.read_bytes()
            assert exported.read("songs/001/original.wav") == media
        assert (track / "video.mp4").read_bytes() == (source / "video.mp4").read_bytes()
        (source / "cover.jpg").write_bytes(square(art))
        with_art = cache / "with-art.zip"
        write_pack(Job(), with_art, "Art", [(source, "original.wav", {"title":"New"})], {source.name:-1.25})
        restored = cache / "restored"
        restored.mkdir()
        assert import_pack(Job(), restored, with_art, sha256(with_art.read_bytes()).hexdigest())["imported"] == 1
        restored_song = next(restored.iterdir())
        assert cover_info(restored_song) and (restored_song / "cover.jpg").read_bytes() == (source / "cover.jpg").read_bytes()
        assert json.loads(test_request(restored, "GET /api/library")[2])[0]["lyricOffset"] == -1.25
        (source / "video.mp4").write_bytes(b"corrupt")
        broken = cache / "broken.zip"
        write_pack(Job(), broken, "Broken", [(track, "original.wav", {}), (source, "original.wav", {})])
        try:
            import_pack(Job(), destination, broken, sha256(broken.read_bytes()).hexdigest())
        except ValueError:
            assert set(destination.iterdir()) == {track, destination / "pack-exports"}
        else:
            raise AssertionError("Corrupt second song accepted")
        with ZipFile(archive, "a") as unsafe:
            unsafe.writestr("../outside.txt", "unexpected path")
        try:
            import_pack(Job(), destination, archive, digest)
        except ValueError:
            pass
        else:
            raise AssertionError("Unexpected archive path accepted")
    print("Passed routes, cache, session, aligned stems, mocked search, playable ZIP, duplicate and corrupt imports.")


if __name__ == "__main__":
    verify()
