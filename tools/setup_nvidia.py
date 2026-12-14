"""Install NVIDIA PyTorch beside the existing CPU runtime."""
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory
import subprocess
import sys

from karaoke.media import GPU_PACKAGES
from .build_portable import ROOT, run, verify_separation

CUDA_INDEX = "https://download.pytorch.org/whl/cu124"
CUDA_VERSIONS = ("torch==2.5.1+cu124", "torchaudio==2.5.1+cu124")
WHEEL_SUFFIX = ".whl"
GPU_CHECK = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "import torch, torchaudio; "
    "assert torch.version.cuda and torch.cuda.is_available(), 'PyTorch could not access an NVIDIA GPU'; "
    "value = torch.arange(8, device='cuda').sum().item(); assert value == 28; "
    "print('CUDA ready:', torch.cuda.get_device_name(0), '| CUDA', torch.version.cuda)"
)


def install():
    python = ROOT / "runtime" / "python.exe"
    if not python.is_file() or sys.version_info[:2] != (3, 11):
        raise ValueError("Run Setup-Working-Folder.cmd before installing NVIDIA support.")
    nvidia_smi = which("nvidia-smi")
    if nvidia_smi:
        run(ROOT, [nvidia_smi, "--query-gpu=name,driver_version", "--format=csv,noheader"])
    if GPU_PACKAGES.exists():
        if not (GPU_PACKAGES / "ready").is_file():
            raise ValueError("The gpu-packages folder is incomplete. Move it aside and run setup again.")
        run(ROOT, [str(python), "-I", "-c", GPU_CHECK, str(GPU_PACKAGES)])
        print("NVIDIA support is already installed. Leave Separation on Auto.")
        return
    with TemporaryDirectory(dir=ROOT, prefix=".rrm-nvidia-") as directory:
        staging = Path(directory)
        packages = staging / "gpu-packages"
        wheels = ROOT / "gpu-wheels"
        local_names = [f"{name.replace('==', '-')}-cp311-cp311-win_amd64{WHEEL_SUFFIX}" for name in CUDA_VERSIONS]
        source = ["--index-url", CUDA_INDEX]
        if all((wheels / name).is_file() for name in local_names):
            source = ["--no-index", "--find-links", str(wheels)]
            print("Installing CUDA from the local gpu-wheels folder...", flush=True)
        else:
            print("Downloading CUDA-enabled PyTorch and TorchAudio. This is a multi-gigabyte download.", flush=True)
        run(ROOT, [str(python), "-I", "-m", "pip", "--isolated", "--disable-pip-version-check",
                   "install", "--retries", "1", "--timeout", "15", "--only-binary=:all:", "--no-deps",
                   "--target", str(packages), *source, *CUDA_VERSIONS])
        run(ROOT, [str(python), "-I", "-c", GPU_CHECK, str(packages)])
        print("Testing separation on the NVIDIA GPU...", flush=True)
        verify_separation(ROOT, python, staging, cuda_packages=packages)
        (packages / "ready").touch()
        packages.rename(GPU_PACKAGES)
    print("NVIDIA separation is ready. Restart Start-Karaoke.cmd and leave Separation on Auto.")


if __name__ == "__main__":
    try:
        install()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"NVIDIA setup could not finish: {error}", file=sys.stderr)
        sys.exit(1)
