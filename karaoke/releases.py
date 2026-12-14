"""Install a verified portable AKL release next to the current installation."""

import os
import re
from hashlib import sha256
from pathlib import Path
from shutil import disk_usage
from stat import S_IFLNK, S_IFMT
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import urlopen
from zipfile import ZipFile

from . import __version__

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = "AKL-Portable-CPU.zip"
BUNDLE = "Any-Karaoke-Locally"
MAX_BYTES = 8 * 1024**3
VERSION = re.compile(r"v?(\d{1,5})\.(\d{1,5})\.(\d{1,5})")
WINDOWS_RESERVED = re.compile(r"(?i)(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\..*)?")
REQUIRED = {
    "Start-Desktop.cmd", "desktop/AKL.exe", "runtime/python.exe",
    "karaoke/web/index.html", "models/955717e8-8726e21a.th", "bin/ffmpeg.exe",
}


def release_info(read_json):
    repo = os.environ.get("AKL_RELEASE_REPO", "vlatk/akl").strip()
    if not repo:
        return {"current": __version__, "state": "unconfigured"}
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}", repo):
        raise ValueError("AKL_RELEASE_REPO must be a GitHub owner/repository.")
    release = read_json(f"https://api.github.com/repos/{repo}/releases/latest")
    tag = release.get("tag_name", "")
    current = VERSION.fullmatch(__version__)
    version = VERSION.fullmatch(tag)
    if not version or not current:
        raise ValueError("The published AKL release must have a stable vX.Y.Z tag.")
    info = {"current": __version__, "latest": tag, "state": "current"}
    if tuple(map(int,version.groups())) <= tuple(map(int,current.groups())):
        return info
    expected_url = f"https://github.com/{repo}/releases/download/{tag}/{ARCHIVE}"
    for asset in release.get("assets", []):
        size = asset.get("size")
        digest = asset.get("digest") or ""
        url = asset.get("browser_download_url") or ""
        if (asset.get("name") == ARCHIVE and url.casefold() == expected_url.casefold()
                and re.fullmatch(r"sha256:[a-f0-9]{64}", digest)
                and type(size) is int and 0 < size <= MAX_BYTES):
            return info | {"state":"available", "size":size, "digest":digest[7:], "url":expected_url}
    return info | {"state":"no-package"}


def extract_release(job, archive, destination):
    files = set()
    size = 0
    with ZipFile(archive) as source:
        members = source.infolist()
        names = set()
        for item in members:
            relative = item.filename.removesuffix("/")
            parts = relative.split("/")
            if (not parts or parts[0] != BUNDLE or
                any(not part or part.strip(" .") != part or WINDOWS_RESERVED.fullmatch(part)
                    or re.search(r'[\\:<>"|?*\x00-\x1f]',part) for part in parts) or
                S_IFMT(item.external_attr >> 16) == S_IFLNK):
                raise ValueError("Unexpected path in AKL release archive.")
            if item.is_dir():
                continue
            name = "/".join(parts[1:])
            if not name or name.casefold() in names:
                raise ValueError("Duplicate or invalid file in AKL release archive.")
            names.add(name.casefold())
            files.add(name)
            size += item.file_size
        if not REQUIRED.issubset(files) or size > MAX_BYTES:
            raise ValueError("The release does not contain a complete AKL package.")
        if disk_usage(destination.parent).free < size:
            raise ValueError("Not enough disk space for the new AKL installation.")
        for item in members:
            if item.is_dir():
                continue
            job.check()
            target = destination.joinpath(*item.filename.split("/")[1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            with source.open(item) as stream, target.open("xb") as file:
                while chunk := stream.read(1024**2):
                    job.check()
                    file.write(chunk)


def install_release(job, release, root=ROOT):
    if release["state"] != "available":
        raise ValueError("No compatible AKL release is ready to install.")
    destination = root.parent / ("AKL-" + release["latest"].removeprefix("v"))
    if destination.exists():
        raise ValueError(f"That AKL version is already present at {destination}")
    if disk_usage(root.parent).free < release["size"]:
        raise ValueError("Not enough disk space to download the update.")
    with TemporaryDirectory(dir=root.parent, prefix="akl-update-") as temp:
        archive = Path(temp) / ARCHIVE
        job.stage("Downloading AKL", percent=0)
        digest = sha256()
        total = 0
        with urlopen(release["url"], timeout=30) as reply, archive.open("xb") as file:
            host = urlsplit(reply.geturl()).hostname
            if host not in ("github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"):
                raise ValueError("Unexpected GitHub release download host.")
            while chunk := reply.read(1024**2):
                job.check()
                total += len(chunk)
                if total > release["size"]:
                    raise ValueError("The download exceeds its published size.")
                digest.update(chunk)
                file.write(chunk)
                job.stage("Downloading AKL", percent=total*100//release["size"])
        if total != release["size"] or digest.hexdigest() != release["digest"]:
            raise ValueError("The AKL update failed its GitHub checksum.")
        job.stage("Installing AKL")
        staged = Path(temp) / BUNDLE
        extract_release(job,archive,staged)
        job.check()
        staged.rename(destination)
    return {"version":release["latest"],"launcher":str(destination / "Start-Desktop.cmd")}
