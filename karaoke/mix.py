"""Build a seekable multichannel PCM stream with one common sample clock."""
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Lock
import struct
import subprocess
import wave

from .media import MEDIA, program

RATE = 44100
PAD = RATE // 4
FRAME = 12  # 3 independent stereo pairs, signed 16-bit


def header(frames):
    size = frames * FRAME
    # WAVE_FORMAT_EXTENSIBLE, six discrete channels. JS routes pairs to stereo.
    return struct.pack("<4sI8sIHHIIHHHHI16s4sI", b"RIFF", size + 60, b"WAVEfmt ", 40,
                       0xfffe, 6, RATE, RATE*FRAME, FRAME, 16, 22, 16, 0x3f,
                       bytes.fromhex("0100000000001000800000aa00389b71"), b"data", size)


def demo_pcm(web):
    """The small demo also runs without an FFmpeg or NumPy installation."""
    channels = []
    for name in ("demo.wav", "demo-instrumental.wav", "demo-vocals.wav"):
        with wave.open(str(web / name)) as song:
            channels.append(song.readframes(song.getnframes()))
    frames = len(channels[0]) // 2
    data = bytearray(frames * FRAME)
    for index, samples in enumerate(channels):
        for byte in range(2):
            for side in range(2):
                data[4*index+side*2+byte::FRAME] = samples[byte::2]
    return header(frames) + data


def measure(frames):
    """Estimate common encoder padding from the sum of the two stems.

    Only correct a repeatable, strongly correlated peak, including negative
    lags. Reject unrelated versions and silence rather than assuming MP3 delay.
    """
    import numpy as np
    length = min(len(frames), 65536)
    if length < 4096:
        return 0
    limit = min(RATE // 10, length // 5)
    offsets = []
    for start in np.unique(np.linspace(0, len(frames)-length, 5, dtype=int)):
        data = frames[start:start+length].astype(np.float32)
        x = data[:,0]+data[:,1]
        y = data[:,2:].sum(axis=1)
        x -= x.mean()
        y -= y.mean()
        energy = np.linalg.norm(x)*np.linalg.norm(y)
        if energy < length*16:
            continue
        n = 2*length
        cc = np.fft.irfft(np.fft.rfft(y,n)*np.fft.rfft(x,n).conj(),n)
        region = np.concatenate((cc[-limit:], cc[:limit+1]))
        peak = int(region.argmax())
        if region[peak] / energy >= .65:
            offsets.append(peak-limit)
    if not offsets:
        return 0
    lag = round(median(offsets))
    votes = sum(abs(sample-lag) <= 1 for sample in offsets)
    return lag if votes > len(offsets)/2 and (votes >= 2 or len(frames) <= 2*length) else 0


def prepare(files, target):
    import numpy as np
    tool = program("ffmpeg")
    if not tool:
        raise ValueError("FFmpeg не найден.")
    command = [tool, "-nostdin", "-v", "error"]
    graph = []
    for i, path in enumerate(files):
        command.extend(["-protocol_whitelist", "file", "-format_whitelist",
                        "mov,mp3,wav,flac,ogg,matroska,aac", "-i", str(path)])
        pad = f"pad_len={PAD}" if not i else f"whole_len={RATE*901}"
        graph.append(f"[{i}:a:0]aresample={RATE},aformat=sample_fmts=fltp:channel_layouts=stereo,"
                     f"volume=0.5,apad={pad}[s{i}]")
    graph.append("[s0][s1][s2]join=inputs=3:channel_layout=5.1:"
                 "map=0.0-FL|0.1-FR|1.0-FC|1.1-LFE|2.0-BL|2.1-BR[out]")
    command.extend(["-filter_complex", ";".join(graph), "-map", "[out]", "-t", "901",
                    "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"])
    with target.open("wb") as stream:
        stream.write(header(0))
        stream.flush()
        subprocess.run(command, stdout=stream, stderr=subprocess.PIPE, check=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=100)
    total = (target.stat().st_size - len(header(0))) // FRAME
    count = total - PAD
    if count <= 0:
        raise ValueError("Пустой аудиопоток.")
    samples = np.memmap(target, mode="r+", dtype="<i2", offset=len(header(0)), shape=(total,6))
    lag = measure(samples[:count])
    # Normalize all six channels by one constant. Never independently change
    # the gain of either stem. A short overlapping copy stays bounded in RAM.
    peak = max(16384, int(samples.max()), -int(samples.min()))
    scale = 32112 / peak
    block = 65536
    starts = range(0, count, block)
    for first in (reversed(starts) if lag < 0 else starts):
        end = min(first+block, count)
        out = samples[first:end].astype(np.float32)
        if lag:
            left = max(first, -lag)
            out[:left-first,2:] = 0
            out[left-first:,2:] = samples[left+lag:end+lag,2:]
        samples[first:end] = np.rint(out * scale)
    samples.flush()
    del samples
    with target.open("r+b") as stream:
        stream.write(header(count))
        stream.truncate(len(header(count)) + count*FRAME)
    return lag


class MixCache:
    """Temporary working set for the current and previous song only."""
    def __init__(self):
        self.temp = TemporaryDirectory(prefix="rrm-audio-", ignore_cleanup_errors=True)
        self.lock = Lock()
        self.entries = {}

    def get(self, root, key, web):
        if key == "demo":
            sources = ()
        else:
            folder = root / key
            original = next((p for p in folder.glob("original.*") if p.suffix in MEDIA), None)
            if not original:
                raise ValueError("Нет оригинала.")
            sources = (original, folder / "instrumental.mp3", folder / "vocals.mp3")
        signature = tuple((path.name, path.stat().st_mtime_ns, path.stat().st_size) for path in sources)
        with self.lock:
            target = Path(self.temp.name) / (key + ".wav")
            if self.entries.get(key) != signature:
                staged = target.with_suffix(".part")
                try:
                    if sources:
                        prepare(sources, staged)
                    else:
                        staged.write_bytes(demo_pcm(web))
                    staged.replace(target)
                finally:
                    staged.unlink(missing_ok=True)
            self.entries.pop(key, None)
            self.entries[key] = signature
            for old in list(self.entries)[:-2]:
                try:
                    (target.parent / (old + ".wav")).unlink(missing_ok=True)
                except PermissionError:
                    continue
                del self.entries[old]
            return target

    def close(self):
        with self.lock:
            self.temp.cleanup()
