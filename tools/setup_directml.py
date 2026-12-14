"""Install and verify a local DirectML/MDX backend without replacing Demucs."""

import argparse
import json
import platform
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from hashlib import file_digest

from karaoke.mdx import DML_DIR, MODEL, MODEL_SHA256
from karaoke.media import program
from .setup_youtube import download

ROOT = DML_DIR.parent
MODEL_URL = "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/" + MODEL
ORT = "onnxruntime-directml==1.24.4"


def install(adapter):
    if sys.platform != "win32" or platform.machine().lower() not in ("amd64","x86_64"):
        raise ValueError("DirectML setup requires Windows x64.")
    if not 0 <= adapter <= 15:
        raise ValueError("Select an adapter number from 0 to 15.")
    ffmpeg = program("ffmpeg")
    if not ffmpeg:
        raise ValueError("Install FFmpeg first.")

    def run(*args):
        subprocess.run(args,cwd=ROOT,check=True)

    with TemporaryDirectory(dir=ROOT,prefix="akl-directml-") as temp:
        working = Path(temp)
        staged = working/"backend"
        staged.mkdir()
        existing = (DML_DIR/"packages"/"onnxruntime").is_dir() and (DML_DIR/MODEL).is_file()
        if existing:
            installation = DML_DIR
            with (DML_DIR/MODEL).open("rb") as model:
                if file_digest(model,"sha256").hexdigest()!=MODEL_SHA256:
                    raise ValueError("The bundled DirectML model failed the checksum.")
        else:
            installation = staged
            print("Installing isolated ONNX Runtime DirectML…",flush=True)
            run(sys.executable,"-I","-m","pip","--isolated","--disable-pip-version-check","install",
                "--index-url","https://pypi.org/simple","--retries","1","--timeout","15","--no-compile",
                "--only-binary=:all:","--target",str(staged/"packages"),ORT,"numpy<2","sympy==1.13.1")
            print("Downloading verified MDX instrumental model…",flush=True)
            download(MODEL_URL,staged/MODEL,MODEL_SHA256)
        source = working/"smoke.wav"
        run(ffmpeg,"-nostdin","-v","error","-i",str(ROOT/"karaoke"/"web"/"demo.wav"),
            "-t","1","-ac","2","-ar","44100","-c:a","pcm_s16le",str(source))
        print(f"Testing separation on DirectML adapter {adapter}…",flush=True)
        run(sys.executable,"-E","-s",str(ROOT/"karaoke"/"mdx.py"),str(source),str(working),
            "--installation",str(installation),"--adapter",str(adapter),"--verify")
        for stem in ("instrumental","vocals"):
            run(ffmpeg,"-nostdin","-v","error","-xerror","-i",str(working/(stem+".wav")),"-f","null","-")
        (working/"ready.json").write_text(json.dumps({"adapter":adapter,"runtime":ORT}),encoding="utf-8")
        if not existing:
            (working/"ready.json").replace(staged/"ready.json")
            if DML_DIR.exists():
                raise ValueError("The DirectML directory already exists but its installation is incomplete.")
            staged.rename(DML_DIR)
        else:
            (working/"ready.json").replace(DML_DIR/"ready.json")
    print("DirectML separation verified.",flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter",type=int,default=0)
    args = parser.parse_args()
    try:
        install(args.adapter)
    except (OSError,ValueError,subprocess.CalledProcessError) as error:
        print(f"DirectML setup failed: {error}",file=sys.stderr)
        sys.exit(1)
