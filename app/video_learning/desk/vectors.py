"""Isolated sherpa-onnx worker. Feature vectors never travel over the web API."""
import json
import os
from pathlib import Path
import sys
import wave


def main():
    root, source = [Path(p).resolve(strict=True) for p in sys.argv[1:]]
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from diarizer import sherpa_runtime
    sherpa = sherpa_runtime(root)
    import numpy as np
    os.chdir(root)
    conf = sherpa.SpeakerEmbeddingExtractorConfig(model="embedding.onnx", num_threads=1)
    if not conf.validate():
        raise ValueError("model")
    extractor = sherpa.SpeakerEmbeddingExtractor(conf)
    output = {}
    with wave.open(str(source), "rb") as audio:
        if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) != (16000, 1, 2):
            raise ValueError("PCM required")
        for key, spans in json.load(sys.stdin).items():
            output[key] = []
            for a, b in spans:
                if not 0 <= a < b or b-a > 13:
                    raise ValueError("timestamps")
                audio.setpos(round(a*16000))
                data = audio.readframes(round((b-a)*16000))
                samples = np.frombuffer(data, "<i2").astype(np.float32)/32768
                stream = extractor.create_stream()
                stream.accept_waveform(sample_rate=16000, waveform=samples)
                stream.input_finished()
                if not extractor.is_ready(stream):
                    raise ValueError("insufficient speech")
                vec = np.asarray(extractor.compute(stream), dtype=np.float64)
                output[key].append((vec/np.linalg.norm(vec)).tolist())
    print(json.dumps(output, allow_nan=False))


if __name__ == "__main__":
    main()
