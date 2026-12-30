"""Local inference worker. No credentials, remote models, model registration or cloud calls."""
import json
import os
from pathlib import Path
import sys
import wave


def sherpa_runtime(root):
    if root:
        sys.path.insert(0, str(root))
        if os.name == "nt":
            # Retain the DLL search handle for the lifetime of this worker.
            sys._speaker_dll = os.add_dll_directory(str(root / "sherpa_onnx/lib"))
    import sherpa_onnx
    return sherpa_onnx


def sherpa(root, data, count, threshold):
    s = sherpa_runtime(root)
    # Some Windows ONNX readers require an ASCII path, so resolve inside a private cwd.
    os.chdir(root)
    conf = s.OfflineSpeakerDiarizationConfig(
        segmentation=s.OfflineSpeakerSegmentationModelConfig(
            pyannote=s.OfflineSpeakerSegmentationPyannoteModelConfig(
                model="segmentation.onnx", window_shift_ratio=0.30 if count else 0.25),
            num_threads=1),
        embedding=s.SpeakerEmbeddingExtractorConfig(model="embedding.onnx", num_threads=1),
        clustering=s.FastClusteringConfig(num_clusters=count or -1, threshold=threshold),
        min_duration_on=0.3, min_duration_off=0.5)
    if not conf.validate():
        raise ValueError("model config")
    engine = s.OfflineSpeakerDiarization(conf)
    import numpy as np
    samples = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768
    result = engine.process(samples)
    return [{"start": x.start, "end": x.end, "speaker_id": x.speaker}
            for x in result.sort_by_start_time()]


def pyannote(root, data, count):
    # A user-provided local Community-1 directory and a compatible environment are required.
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      PYANNOTE_METRICS_ENABLED="0", DO_NOT_TRACK="1")
    import torch
    from pyannote.audio import Pipeline
    pipeline = Pipeline.from_pretrained(str(root))
    samples = torch.frombuffer(bytearray(data), dtype=torch.int16).float().unsqueeze(0)/32768
    result = pipeline({"waveform": samples, "sample_rate": 16000},
                      **({"num_speakers": count} if count else {}))
    return [{"start": t.start, "end": t.end, "speaker_id": who}
            for t, who in result.speaker_diarization]


def main():
    engine, models, source, count, threshold = sys.argv[1:]
    root = Path(models).resolve(strict=True)
    if engine not in ("sherpa", "pyannote"):
        raise ValueError("engine")
    with wave.open(source, "rb") as audio:
        if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) != (16000, 1, 2):
            raise ValueError("16k mono required")
        data = audio.readframes(audio.getnframes())
    rows = (sherpa(root, data, int(count), float(threshold)) if engine == "sherpa"
            else pyannote(root, data, int(count)))
    print(json.dumps(rows, allow_nan=False))


if __name__ == "__main__":
    main()
