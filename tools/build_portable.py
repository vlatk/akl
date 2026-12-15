"""Build a relocatable Windows x64 AKL package."""
import argparse
from hashlib import sha256
from pathlib import Path, PurePosixPath
from posixpath import normpath
import os
import platform
from shutil import copyfile, copyfileobj, copytree, which
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile, ZIP_DEFLATED

from . import setup_youtube

ROOT = Path(__file__).resolve().parents[1]
PYTHON = "3.11.9"
NUGET = f"https://api.nuget.org/v3-flatcontainer/python/{PYTHON}/python.{PYTHON}.nupkg"
DENO = "2.9.9"
DENO_ASSET = f"https://github.com/denoland/deno/releases/download/v{DENO}/deno-x86_64-pc-windows-msvc.zip"
DENO_SHA256 = "efdeb5d780faba02b4af2dddaaae6b360c188f97f0e43774df56e0240b7aeade"
WEIGHT_NAME = "955717e8-8726e21a.th"
WEIGHTS = "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/" + WEIGHT_NAME
TORCH_INDEX = "https://download.pytorch.org/whl/cpu"
APP_FILES = ("Start-Desktop.cmd", "Start-Karaoke.cmd", "Setup-YouTube.cmd", "Setup-NVIDIA.cmd",
             "Offline-Demo.html", "README.md", "LICENSE", "Uninstall-AKL.ps1")
DESKTOP_FILES = ("AKL.exe", "WebView2Loader.dll", "Microsoft.Web.WebView2.Core.dll",
                 "Microsoft.Web.WebView2.WinForms.dll")
WEBVIEW_INSTALLER = "MicrosoftEdgeWebView2RuntimeInstallerX64.exe"


def fetch(url, target):
    digest = sha256()
    with urlopen(url, timeout=60) as response, target.open("wb") as stream:
        while block := response.read(1024 * 1024):
            stream.write(block)
            digest.update(block)
    return digest.hexdigest()


def safe_members(archive, prefix):
    for member in archive.infolist():
        parts = PurePosixPath(member.filename).parts
        if member.is_dir() or not parts or parts[0] != prefix:
            continue
        dest = parts[1:]
        if not dest or normpath(member.filename) != member.filename or any(
            part in (".", "..") or "\\" in part or ":" in part for part in dest
        ):
            raise ValueError(f"Unexpected member in the runtime package: {member.filename}")
        yield member, Path(*dest)


def install_python(staging, runtime):
    package = staging / "python.nupkg"
    print(f"Downloading private Python {PYTHON}...", flush=True)
    fetch(NUGET, package)
    with ZipFile(package) as archive:
        for member, relative in safe_members(archive, "tools"):
            target = runtime / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, target.open("wb") as stream:
                copyfileobj(source, stream)
    python = runtime / "python.exe"
    if not python.is_file():
        raise ValueError("The Python package did not contain python.exe.")
    return python


def bundled_env(bundle):
    env = dict(os.environ)
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    env["PYTHONNOUSERSITE"] = "1"
    env["PATH"] = str(bundle / "bin") + os.pathsep + env.get("PATH", "")
    return env


def run(bundle, command):
    subprocess.run(command, cwd=bundle, env=bundled_env(bundle), check=True)


def install_inference(bundle, python):
    print("Installing CPU Demucs and its dependencies into the private runtime...", flush=True)
    pip = [str(python), "-I", "-m", "pip", "--isolated", "--disable-pip-version-check"]
    if subprocess.run(pip + ["--version"], cwd=bundle, env=bundled_env(bundle),
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        run(bundle, [str(python), "-I", "-m", "ensurepip", "--upgrade"])
    run(bundle, pip + ["install", "--no-cache-dir", "--index-url", TORCH_INDEX,
                       "torch==2.5.1", "torchaudio==2.5.1"])
    run(bundle, pip + ["install", "--no-cache-dir", "--index-url", "https://pypi.org/simple/",
                       "demucs==4.0.1", "numpy<2"])


def install_model(model):
    model.parent.mkdir(parents=True, exist_ok=True)
    print("Downloading the htdemucs model...", flush=True)
    if not fetch(WEIGHTS, model).startswith("8726e21a"):
        raise ValueError("The model failed the checksum published in the Demucs file name.")


def install_deno(staging, target):
    package = staging / "deno.zip"
    setup_youtube.download(DENO_ASSET, package, DENO_SHA256)
    with ZipFile(package) as archive, archive.open("deno.exe") as source, target.open("wb") as stream:
        copyfileobj(source, stream)


def verify_bundle(bundle, python, staging):
    for name in ("ffmpeg", "ffprobe", "yt-dlp", "deno"):
        flag = "-version" if name in ("ffmpeg", "ffprobe") else "--version"
        run(bundle, [str(bundle / "bin" / (name + ".exe")), flag])
    verify_separation(bundle, python, staging)


def verify_separation(bundle, python, staging, cuda_packages=None):
    if cuda_packages is None:
        run(bundle, [str(python), "-s", "-c",
                     "import karaoke, numpy, torch, torchaudio, demucs; assert torch.version.cuda is None"])
    cache = staging / "smoke-cache"
    song = cache / "smoke" / "original.wav"
    song.parent.mkdir(parents=True)
    ffmpeg = which("ffmpeg", path=bundled_env(bundle)["PATH"])
    if not ffmpeg:
        raise FileNotFoundError("FFmpeg was not found for the separation test.")
    run(bundle, [ffmpeg, "-nostdin", "-v", "error", "-t", "1",
                 "-i", "karaoke/web/demo.wav", str(song)])
    device = "cuda" if cuda_packages is not None else "cpu"
    script = ("import sys; from pathlib import Path; from karaoke.media import Job, separate; "
              "device = sys.argv[2]; packages = Path(sys.argv[3]) if device == 'cuda' else None; "
              "result = separate(Job(), Path(sys.argv[1]), 'smoke', device, packages); "
              "assert result['device'] == device and result['instrumental'] and result['vocals']")
    run(bundle, [str(python), "-s", "-c", script, str(cache), device, str(cuda_packages or "")])
    for stem in ("instrumental", "vocals"):
        run(bundle, [ffmpeg, "-nostdin", "-v", "error", "-xerror", "-i", str(song.with_name(stem + ".mp3")),
                     "-f", "null", "-"])


def installed_files(gpu):
    required = ("runtime/python.exe","runtime/Lib/site-packages/demucs/__init__.py",
                "bin/yt-dlp.exe","bin/ffmpeg.exe","bin/ffprobe.exe","bin/deno.exe",
                "models/"+WEIGHT_NAME, "prerequisites/"+WEBVIEW_INSTALLER)
    if gpu:
        from karaoke.mdx import MODEL
        required += ("gpu-packages/ready","directml/"+MODEL,"directml/packages/onnxruntime/__init__.py")
    for path in required:
        if not (ROOT/path).is_file():
            raise FileNotFoundError(f"Missing component: {path}")
    for relative in APP_FILES:
        yield Path(relative)
    for path in sorted((ROOT/"docs").glob("*.png")):
        yield path.relative_to(ROOT)
    for name in DESKTOP_FILES:
        yield Path("desktop")/name
    for name in ("build_portable.py","setup_youtube.py","setup_nvidia.py","setup_directml.py"):
        yield Path("tools")/name
    folders = ("karaoke","runtime","bin","models","prerequisites")
    if gpu:
        folders += ("gpu-packages","directml")
    for name in folders:
        for directory, subfolders, files in os.walk(ROOT/name):
            subfolders[:] = sorted(f for f in subfolders if f not in ("__pycache__",".pytest_cache",".git"))
            for entry in sorted(files):
                path=Path(directory,entry).relative_to(ROOT)
                # The verified adapter number belongs to the source computer.
                if path != Path("directml/ready.json") and path.suffix not in (".pyc",".pyo",".lib"):
                    yield path


def build_installed(output, staging, gpu):
    files=list(installed_files(gpu))
    verify_bundle(ROOT,ROOT/"runtime"/"python.exe",staging)
    temporary_zip=staging/"portable.zip"
    print("Writing the installed components directly to the ZIP...",flush=True)
    with ZipFile(temporary_zip,"w",ZIP_DEFLATED,compresslevel=2) as archive:
        for path in files:
            archive.write(ROOT/path,(Path("Any-Karaoke-Locally")/path).as_posix())
    temporary_zip.rename(output)


def build(output, from_workspace=False, with_gpu=False):
    output = output.resolve()
    if output.exists():
        raise ValueError(f"{output.name} already exists. Choose a new filename.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix="rrm-build-") as directory:
        staging = Path(directory)
        if from_workspace:
            build_installed(output,staging,with_gpu)
            print(f"Portable package built: {output}",flush=True)
            return
        bundle = staging / "Any-Karaoke-Locally"
        bundle.mkdir()
        bin_dir = bundle / "bin"
        bin_dir.mkdir()
        for name in APP_FILES:
            copyfile(ROOT / name, bundle / name)
        if (ROOT / "docs").is_dir():
            copytree(ROOT / "docs", bundle / "docs")
        (bundle / "desktop").mkdir()
        for name in DESKTOP_FILES:
            copyfile(ROOT / "desktop" / name, bundle / "desktop" / name)
        copytree(ROOT / "karaoke", bundle / "karaoke",
                 ignore=lambda directory, names: {"__pycache__"})
        (bundle / "tools").mkdir()
        for module in ("build_portable.py","setup_youtube.py","setup_nvidia.py","setup_directml.py"):
            copyfile(ROOT / "tools" / module,bundle / "tools" / module)
        python = install_python(staging, bundle / "runtime")
        setup_youtube.install_yt(staging, bin_dir)
        setup_youtube.install_ffmpeg(staging, bin_dir)
        install_deno(staging, bin_dir / "deno.exe")
        install_inference(bundle, python)
        install_model(bundle / "models" / WEIGHT_NAME)
        verify_bundle(bundle, python, staging)
        print("Packing the verified runtime...", flush=True)
        temporary_zip = staging / "portable.zip"
        with ZipFile(temporary_zip, "w", ZIP_DEFLATED, compresslevel=3) as archive:
            for file in bundle.rglob("*"):
                if not file.is_file():
                    continue
                relative = file.relative_to(staging)
                if "__pycache__" not in relative.parts:
                    archive.write(file, relative.as_posix())
        temporary_zip.rename(output)
    print(f"Portable package built: {output}",flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--from-workspace",action="store_true",help="Copy the already installed components.")
    parser.add_argument("--with-gpu",action="store_true",help="Include the installed CUDA and DirectML backends.")
    args = parser.parse_args()
    if platform.system() != "Windows" or platform.machine().lower() not in ("amd64", "x86_64"):
        parser.error("Build this package on Windows x64.")
    if args.with_gpu and not args.from_workspace:
        parser.error("--with-gpu requires --from-workspace.")
    name = "AKL-Portable-Full.zip" if args.with_gpu else "AKL-Portable-CPU.zip"
    try:
        build(args.output or ROOT/"dist"/name,args.from_workspace,args.with_gpu)
    except (OSError, ValueError, IndexError, subprocess.CalledProcessError) as error:
        print(f"Portable build could not finish: {error}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
