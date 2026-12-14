"""Use Fontshare directly or a local copy fetched for this installation."""

from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen

FONTSHARE = (
    "https://cdn.fontshare.com/wf/LAFFD4SDUCDVQEXFPDC7C53EQ4ZELWQI/"
    "PXCT3G6LO6ICM5I3NTYENYPWJAECAWDD/GHM6WVH6MILNYOOCXHXB5GTSGNTMGXZR.woff2"
)
SATO_SHA256 = "353a7fbfb4475f0c31470a7449226006cb64211c71055ca9db860a8acdaa9f68"


def font_file(cache):
    return cache/"fonts"/"Satoshi-Bold.woff2"


def font_stylesheet(cache):
    return b'@font-face{font-family:Satoshi;font-style:normal;font-weight:700;font-display:swap;src:url("/font/satoshi-bold.otf") format("opentype")}'


def install_satoshi(job, cache):
    target = font_file(cache)
    if target.is_file() and sha256(target.read_bytes()).hexdigest()==SATO_SHA256:
        return {"installed":"font"}
    job.stage("Downloading the Satoshi font")
    request = Request(FONTSHARE,headers={"User-Agent":"Any-Karaoke-Locally/0.2.0"})
    with urlopen(request,timeout=12) as response:
        data=response.read(512*1024+1)
    if not data.startswith(b"wOF2") or sha256(data).hexdigest()!=SATO_SHA256:
        raise ValueError("The font downloaded from Fontshare failed verification.")
    job.check()
    target.parent.mkdir(exist_ok=True)
    with NamedTemporaryFile(dir=target.parent,delete=False) as stream:
        staged=Path(stream.name)
        stream.write(data)
    try:
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)
    return {"installed":"font"}
