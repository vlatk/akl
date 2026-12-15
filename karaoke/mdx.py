"""Streaming MDX separation using ONNX Runtime DirectML for inference."""

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import wave

MODEL = "UVR-MDX-NET-Inst_HQ_3.onnx"
MODEL_SHA256 = "317554b07fe1ea5279a77f2b1520a41ea4b93432560c4ffd08792c30fddf9adc"
DML_DIR = Path(__file__).resolve().parents[1] / "directml"
EXECUTION_PROVIDER = "DmlExecutionProvider"
RATE = 44100
FFT_SIZE, FREQ_BINS, FRAMES = 6144, 3072, 256
FFT_HOP = 1024
WINDOW = FFT_HOP * (FRAMES - 1)
STRIDE = WINDOW // 2
COMPENSATION = 1.022


def directml_adapters():
    if sys.platform != "win32":
        return []
    import ctypes as c
    import uuid

    class Description(c.Structure):
        _fields_ = [
            ("name",c.c_wchar*128),("vendor",c.c_uint32),("device",c.c_uint32),
            ("subsystem",c.c_uint32),("revision",c.c_uint32),
            ("dedicated",c.c_size_t),("system",c.c_size_t),("shared",c.c_size_t),
            ("luid",c.c_uint32*2),("flags",c.c_uint32),
        ]

    def method(pointer, index, result, *args):
        table = c.cast(pointer,c.POINTER(c.POINTER(c.c_void_p))).contents
        return c.WINFUNCTYPE(result,c.c_void_p,*args)(table[index])

    try:
        create = c.WinDLL("dxgi").CreateDXGIFactory1
        create.argtypes = (c.c_void_p,c.POINTER(c.c_void_p))
        create.restype = c.c_long
    except (OSError,AttributeError):
        return []
    factory = c.c_void_p()
    iid = c.create_string_buffer(uuid.UUID("770aae78-f26f-4dba-a829-253c83d1b387").bytes_le)
    if create(iid,c.byref(factory)) < 0:
        return []
    results = []
    try:
        enumerate_adapter = method(factory,12,c.c_long,c.c_uint32,c.POINTER(c.c_void_p))
        for index in range(16):
            adapter = c.c_void_p()
            if enumerate_adapter(factory,index,c.byref(adapter)) < 0:
                break
            try:
                info = Description()
                get_description = method(adapter,10,c.c_long,c.POINTER(Description))
                if get_description(adapter,c.byref(info)) == 0 and not info.flags & 2:
                    results.append({"index":index,"name":info.name})
            finally:
                method(adapter,2,c.c_ulong)(adapter)
    finally:
        method(factory,2,c.c_ulong)(factory)
    return results


def directml_config():
    if sys.platform != "win32":
        return None
    try:
        cfg = json.loads((DML_DIR / "ready.json").read_text(encoding="utf-8"))
        device = cfg["adapter"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    ready = (DML_DIR / MODEL).is_file() and (DML_DIR / "packages" / "onnxruntime").is_dir()
    return cfg if ready and type(device) is int and 0 <= device <= 15 else None


def infer(input_path, folder, model, adapter, verify=False):
    import numpy as np
    import onnxruntime as ort
    import torch

    torch.set_num_threads(2)
    options = ort.SessionOptions()
    options.enable_mem_pattern = False
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.intra_op_num_threads = 2
    options.enable_profiling = verify
    options.profile_file_prefix = str(folder / "directml-profile")
    if EXECUTION_PROVIDER not in ort.get_available_providers():
        raise RuntimeError("The installed ONNX Runtime does not include DirectML.")
    session = ort.InferenceSession(str(model), sess_options=options,
                                   providers=[(EXECUTION_PROVIDER, {"device_id":adapter})])
    if EXECUTION_PROVIDER not in session.get_providers():
        raise RuntimeError(f"DirectML could not initialize adapter {adapter}.")
    session.disable_fallback()
    input_name = session.get_inputs()[0].name
    analysis = torch.hann_window(FFT_SIZE)
    crossfade = np.hanning(WINDOW + 1)[:-1].astype(np.float32)

    def separate_window(samples):
        spectrum = torch.stft(torch.from_numpy(samples), FFT_SIZE, FFT_HOP,
                              window=analysis,return_complex=True)
        parts = torch.view_as_real(spectrum[:,:FREQ_BINS]).permute(0,3,1,2).reshape(1,4,FREQ_BINS,FRAMES)
        parts[:,:,:3] = 0
        estimate = session.run(None,{input_name:parts.contiguous().numpy()})[0]
        complex_parts = np.zeros((2,FFT_SIZE//2+1,FRAMES,2),np.float32)
        complex_parts[:,:FREQ_BINS]=estimate.reshape(2,2,FREQ_BINS,FRAMES).transpose(0,2,3,1)
        waveform = torch.istft(torch.view_as_complex(torch.from_numpy(complex_parts)),FFT_SIZE,
                               FFT_HOP,window=analysis,length=WINDOW)
        return waveform.numpy()*COMPENSATION

    def pcm(samples):
        return np.rint(np.clip(samples.T*32768,-32768,32767)).astype("<i2").tobytes()

    with wave.open(str(input_path),"rb") as source, ExitStack() as writers:
        params = source.getparams()
        if (params.nchannels,params.sampwidth,params.framerate)!=(2,2,RATE) or not params.nframes:
            raise ValueError("MDX needs a stereo 44.1 kHz PCM recording.")
        backing = writers.enter_context(wave.open(str(folder/"instrumental.wav"),"wb"))
        vocals = writers.enter_context(wave.open(str(folder/"vocals.wav"),"wb"))
        backing.setparams(params)
        vocals.setparams(params)
        previous = np.zeros((2,STRIDE),np.float32)
        tail = np.zeros_like(previous)
        count = written = 0
        with torch.inference_mode():
            while written < params.nframes:
                data = source.readframes(STRIDE)
                frames = len(data)//4
                current = np.zeros_like(previous)
                current[:,:frames] = np.frombuffer(data,"<i2").reshape(-1,2).T/32768.0
                estimate = separate_window(np.concatenate((previous,current),axis=1))*crossfade
                if count:
                    track = (estimate[:,:STRIDE]+tail)[:,:count]
                    if not np.isfinite(track).all():
                        raise RuntimeError("DirectML returned invalid audio.")
                    backing.writeframesraw(pcm(track))
                    vocals.writeframesraw(pcm(previous[:,:count]-track))
                    written += count
                    print(f"{written*100//params.nframes}%|",flush=True)
                previous,count,tail = current,frames,estimate[:,STRIDE:]
    if verify:
        profile = Path(session.end_profiling())
        try:
            events = json.loads(profile.read_text(encoding="utf-8"))
            if not any(event.get("args",{}).get("provider")==EXECUTION_PROVIDER for event in events):
                raise RuntimeError("The model ran without DirectML acceleration.")
        finally:
            profile.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--installation",type=Path,default=DML_DIR)
    parser.add_argument("--adapter",type=int,required=True)
    parser.add_argument("--verify",action="store_true")
    args = parser.parse_args()
    os.environ.setdefault("OMP_NUM_THREADS","2")
    sys.path.insert(0,str(args.installation / "packages"))
    infer(args.input,args.output,args.installation/MODEL,args.adapter,args.verify)


if __name__ == "__main__":
    main()
