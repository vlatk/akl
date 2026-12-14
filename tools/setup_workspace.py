"""Download optional dependencies into the RRM project without building a ZIP."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import platform
import subprocess
import sys
from urllib.error import URLError

from karaoke.media import missing_tools, program, youtube_runtime
from . import build_portable as portable, setup_youtube

ROOT = portable.ROOT
CHECK_RUNTIME = "import torch, torchaudio, demucs; assert torch.version.cuda is None"


def scoped_setup(callback):
    with TemporaryDirectory(dir=ROOT, prefix=".rrm-setup-") as directory:
        callback(Path(directory))


def setup_downloader(staging):
    if not program("yt-dlp"):
        print("Downloading yt-dlp from GitHub...", flush=True)
        setup_youtube.install_yt(staging, ROOT / "bin")


def setup_ffmpeg(staging):
    if missing_tools("ffmpeg", "ffprobe"):
        setup_youtube.install_ffmpeg(staging, ROOT / "bin")


def setup_js(staging):
    if not youtube_runtime():
        print("Downloading Deno from GitHub...", flush=True)
        executable = staging / "deno.exe"
        portable.install_deno(staging, executable)
        executable.replace(ROOT / "bin" / executable.name)


def setup_model(staging):
    models = ROOT / "models"
    target = models / portable.WEIGHT_NAME
    if target.is_file():
        with target.open("rb") as stream:
            if sha256(stream.read()).hexdigest().startswith("8726e21a"):
                return
    temporary = staging / target.name
    portable.install_model(temporary)
    models.mkdir(exist_ok=True)
    temporary.replace(target)


def setup_python(staging):
    destination = ROOT / "runtime"
    python = destination / "python.exe"
    if python.is_file():
        verified = subprocess.run([str(python), "-I", "-c", CHECK_RUNTIME], cwd=ROOT,
                                  env=portable.bundled_env(ROOT), stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
        if verified.returncode:
            raise ValueError(f"{destination} already exists without the required CPU packages. Move it aside and retry.")
        return
    if destination.exists():
        raise ValueError(f"{destination} already exists. Move it aside and retry.")
    runtime = staging / "runtime"
    python = portable.install_python(staging, runtime)
    portable.install_inference(staging, python)
    portable.run(staging, [str(python), "-I", "-c", CHECK_RUNTIME])
    runtime.rename(destination)


def main():
    if platform.system() != "Windows" or platform.machine().lower() not in ("amd64", "x86_64"):
        print("Run working-folder setup on Windows x64.", file=sys.stderr)
        return 1
    (ROOT / "bin").mkdir(exist_ok=True)
    steps = {"yt-dlp": setup_downloader, "FFmpeg and FFprobe": setup_ffmpeg,
             "YouTube JavaScript runtime": setup_js, "htdemucs model": setup_model,
             "Python and CPU separation packages": setup_python}
    errors = 0
    with ThreadPoolExecutor(max_workers=3) as executor:
        tasks = {executor.submit(scoped_setup, action): name for name, action in steps.items()}
        for task in as_completed(tasks):
            name = tasks[task]
            try:
                task.result()
                print(f"Ready: {name}", flush=True)
            except (OSError, ValueError, IndexError, subprocess.CalledProcessError) as error:
                errors += 1
                reason = error.reason if isinstance(error, URLError) else error
                print(f"Could not set up {name}: {reason}", file=sys.stderr, flush=True)
    if errors:
        print("Run Setup-Working-Folder.cmd again to retry missing pieces. Local playback can still start.")
        return 1
    try:
        scoped_setup(lambda staging: portable.verify_separation(ROOT, ROOT / "runtime" / "python.exe", staging))
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"Dependencies are present, but the separation test failed: {error}", file=sys.stderr)
        return 1
    print("Working folder is ready. Run Start-Karaoke.cmd from this folder.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
