import argparse
import os
from pathlib import Path
import subprocess
import tempfile
import sys
from functools import lru_cache
from time import perf_counter

from participation import calculate, write_json


@lru_cache(maxsize=1)
def load_pipeline():
    import torch
    from pyannote.audio import Pipeline

    device = torch.device(os.environ.get("DIARIZATION_DEVICE", "cpu"))
    if device.type == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA unavailable. Check the NVIDIA driver and Docker GPU access.")
    print(f"Diarization device: {device}")
    pipeline = Pipeline.from_pretrained(Path(__file__).resolve().parent / "community-1")
    pipeline.to(device)
    return pipeline


def diarize(audio, num_speakers=None, uploaded=False):
    import soundfile as sf
    import torch

    with tempfile.TemporaryDirectory() as directory:
        wav = Path(directory) / "mono.wav"
        input_options = [
            "-protocol_whitelist", "file,pipe",
            "-format_whitelist", "wav,mp3,flac,ogg,mov,matroska,webm,aac,asf,aiff,avi,amr,ac3,caf,mpc,mpc8,mpeg,mpegts,ape,au,tta,wv,flv,eac3,dts,rm,gsm,loas,dtshd,s337m,spdif",
        ] if uploaded else []
        subprocess.run([
            "ffmpeg", "-nostdin", "-v", "error", *input_options, "-i", str(audio),
            "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)
        ], check=True)
        samples, rate = sf.read(wav, dtype="float32", always_2d=True)
    if not len(samples):
        raise ValueError("Audio track is empty")
    pipeline = load_pipeline()
    options = {} if num_speakers is None else {"num_speakers": num_speakers}
    started = perf_counter()
    result = pipeline({"waveform": torch.from_numpy(samples.T), "sample_rate": rate}, **options)
    print(f"Diarization time: {perf_counter() - started:.3f} s")
    segments = [
        {"start": round(turn.start, 3), "end": round(turn.end, 3), "speaker": speaker}
        for turn, speaker in result.speaker_diarization
    ]
    return segments, len(samples) / rate


def main():
    parser = argparse.ArgumentParser(description="Speaker diarization with pyannote Community-1")
    parser.add_argument("audio", type=Path)
    parser.add_argument("--num-speakers", type=int)
    args = parser.parse_args()
    if not args.audio.is_file() or (args.num_speakers is not None and args.num_speakers < 1):
        parser.error("Expected an audio file and a positive speaker count")
    segments, duration = diarize(args.audio, args.num_speakers)
    output = Path("/output") / args.audio.with_suffix(".json").name
    data = {"audio_file": args.audio.name, "duration_seconds": duration, "segments": segments}
    report = calculate(data, duration)
    write_json(output, data)
    report_path = output.with_suffix(".participation.json")
    write_json(report_path, report)
    print(f"Participation report: {report_path}")
    print(f"{output}: {len(segments)} segments")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        import uvicorn
        uvicorn.run("api:app", host="0.0.0.0", port=8000)
    else:
        main()
