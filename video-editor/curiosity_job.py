"""Separate 3D + Kokoro executor. No Drive and no paid voice or AI code."""
import hashlib
import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path
from narration import generate

HERE = Path(__file__).resolve().parent

def assemble(spec, model_dir, work, blender="blender"):
    started = time.monotonic()
    work = Path(work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    speech = generate(spec["script"], model_dir, work / "voice.wav", voice=spec["voice"])
    target = spec["target_seconds"]
    if speech["duration_seconds"] > target:
        raise ValueError("Narração excede duração escolhida; não cortar a fala nem entregar vídeo incompleto")
    duration = target
    spec_file = work / "spec.json"
    spec_file.write_text(json.dumps(spec), encoding="utf-8")
    subprocess.run([blender, "-b", "-t", "2", "--python", str(HERE / "curiosity_render.py"), "--", "--spec", str(spec_file), "--out", str(work / "frames"), "--duration", str(duration)], check=True)
    subtitle = work / "captions.srt"
    def stamp(value):
        ms = round(value * 1000)
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"
    scenes = spec["scenes"]
    subtitle.write_text("\n\n".join(f"{i+1}\n{stamp(i*duration/len(scenes))} --> {stamp((i+1)*duration/len(scenes))}\n{s['text']}" for i, s in enumerate(scenes)), encoding="utf-8")
    out = work / "final.mp4"
    font = HERE / "fonts" / "DejaVuSans-Bold.ttf"
    if not font.exists(): font = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
    filters = f"scale=720:1280,subtitles={subtitle}:force_style='FontSize=16,MarginV=45,Outline=2',fade=t=out:st={duration-0.6}:d=0.6,drawtext=fontfile={font}:text='@ezio.luke':fontsize=24:fontcolor=white:shadowcolor=black:shadowx=2:shadowy=2:x=w-tw-24:y=24"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", "12", "-i", str(work / "frames/frame-%04d.png"), "-i", str(work / "voice.wav"), "-vf", filters, "-af", f"loudnorm=I=-16:TP=-1.5:LRA=11,apad=whole_dur={duration}", "-t", str(duration), "-r", "24", "-c:v", "libx264", "-preset", "fast", "-crf", "23", "-c:a", "aac", "-b:a", "128k", "-map_metadata", "-1", "-movflags", "+faststart", str(out)], check=True)
    metadata = {**speech, "render_seconds": time.monotonic() - started, "target_seconds": target, "width": 720, "height": 1280, "renderer": "blender-controlled-primitives", "sha256": hashlib.sha256(out.read_bytes()).hexdigest()}
    (work / "result.json").write_text(json.dumps(metadata))
    return out, metadata

def main():
    app = os.environ["APP_URL"].rstrip("/")
    job = os.environ["JOB_ID"]
    token = os.environ["JOB_TOKEN"]
    def request(action, data=None, content_type="application/json"):
        req = urllib.request.Request(f"{app}/api/public/curiosity-jobs/{action}?id={job}", data=data, headers={"Authorization": f"Bearer {token}", "Content-Type": content_type})
        return urllib.request.urlopen(req, timeout=300).read()
    try:
        spec = json.loads(request("spec"))
        out, metadata = assemble(spec, os.environ.get("MODEL_DIR", "models"), "work")
        request("metadata", json.dumps(metadata).encode())
        request("upload", out.read_bytes(), "video/mp4")
    except Exception:
        # Never print callback tokens, URLs or provider payloads in logs.
        request("fail", json.dumps({"error": "Produção 3D interrompida. Verifique a execução; não gerar roteiro novamente automaticamente."}).encode())
        raise RuntimeError("Produção 3D interrompida") from None

if __name__ == "__main__": main()