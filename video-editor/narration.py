"""Local Brazilian Portuguese narration. No paid API or fallback service."""
import argparse
import hashlib
import json
import re
import time
from pathlib import Path

VOICES = ("pf_dora", "pm_alex", "pm_santa")


def select_voice(seed, previous_voice=None):
    """Stable per job; alternate genders and vary the masculine voice."""
    digest = hashlib.sha256(str(seed).encode()).digest()
    if previous_voice == "pf_dora":
        return ("pm_alex", "pm_santa")[digest[0] % 2]
    if previous_voice in ("pm_alex", "pm_santa"):
        return "pf_dora"
    return VOICES[digest[0] % len(VOICES)]


def script_chunks(script):
    text = script.strip()
    if not text:
        raise ValueError("Roteiro vazio")
    # Keep every word, without the engine's long-input truncation.
    words = text.split()
    chunks, current = [], ""
    for word in words:
        if len(word) > 200:
            raise ValueError("Palavra excede o limite de pronúncia")
        if current and len(current) + len(word) + 1 > 200:
            chunks.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    if current:
        chunks.append(current)
    return chunks


class TypedSession:
    """Match speed dtype to the pinned ONNX export, not a package assumption."""
    def __init__(self, session):
        self.session = session

    def get_inputs(self):
        return self.session.get_inputs()

    def run(self, outputs, inputs):
        import numpy as np
        speed = next((i for i in self.get_inputs() if i.name == "speed"), None)
        if speed and speed.type == "tensor(float)":
            inputs = {**inputs, "speed": np.asarray(inputs["speed"], dtype=np.float32)}
        return self.session.run(outputs, inputs)


def generate(script, model_dir, output, voice="auto", seed=None, previous_voice=None):
    if voice == "auto":
        if seed is None:
            raise ValueError("Seleção automática exige identificador estável do vídeo")
        voice = select_voice(seed, previous_voice)
    if voice not in VOICES:
        raise ValueError("Voz brasileira não suportada")
    chunks = script_chunks(script)
    import numpy as np
    import soundfile as sf
    from kokoro_onnx import Kokoro
    started = time.monotonic()
    engine = Kokoro(str(Path(model_dir) / "kokoro-v1.0.onnx"), str(Path(model_dir) / "voices-v1.0.bin"))
    engine.sess = TypedSession(engine.sess)
    parts = []
    for chunk in chunks:
        audio, rate = engine.create(chunk, voice=voice, speed=1.0, lang="pt-br")
        if not len(audio) or not np.isfinite(audio).all():
            raise RuntimeError("Narração inválida; não entregar vídeo sem voz")
        parts.extend([audio, np.zeros(int(rate * 0.12), dtype=np.float32)])
    audio = np.concatenate(parts[:-1])
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(target), audio, rate)
    result = {"engine": "kokoro-onnx", "voice": voice, "language": "pt-BR",
              "script_sha256": hashlib.sha256(script.encode()).hexdigest(),
              "duration_seconds": len(audio) / rate, "generation_seconds": time.monotonic() - started,
              "speech_api_charge": 0, "infrastructure_cost": None}
    target.with_suffix(".json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--script", required=True)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--voice", choices=("auto", *VOICES), default="auto")
    parser.add_argument("--seed", help="Identificador persistido do vídeo")
    parser.add_argument("--previous-voice", choices=VOICES)
    args = parser.parse_args()
    print(json.dumps(generate(Path(args.script).read_text(encoding="utf-8"), args.model_dir, args.out, args.voice, args.seed, args.previous_voice)))