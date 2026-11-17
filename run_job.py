#!/usr/bin/env python3
"""GitHub Actions entry: fetch a render job from the studio, cut the Drive clips with edit.py, upload the result.

Plan B chain (never give up on the first problem): skip clips that fail to download or open,
retry the edit with lighter filters, then with fewer clips, and shrink the file if it is too big.
"""
import json, os, subprocess, sys, traceback, urllib.parse, urllib.request

APP, JOB, TOKEN = os.environ["APP_URL"].rstrip("/"), os.environ["JOB_ID"], os.environ["JOB_TOKEN"]
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import edit  # noqa: E402

MAX_BYTES = 55 * 1024 * 1024


def url(action, **extra):
    return f"{APP}/api/public/video-jobs/{action}?" + urllib.parse.urlencode({"id": JOB, "token": TOKEN, **extra})


def download(i, clip, music=False):
    path = os.path.abspath(f"work/{'music' if music else 'clip'}{i}")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url("file", fileId=clip["id"]), timeout=900) as r, open(path, "wb") as f:
                size = 0
                while chunk := r.read(1 << 20):
                    size += len(chunk)
                    if music and size > 100 * 1024 * 1024:
                        raise ValueError("music exceeds 100 MB")
                    f.write(chunk)
            duration, has_audio = edit.probe(path)
            if duration <= 0 or (music and not has_audio):
                raise ValueError("unreadable media")
            return path
        except Exception as e:  # noqa: BLE001
            print(f"clip {i} attempt {attempt + 1} failed: {e}", flush=True)
    return None


def main():
    spec = json.load(urllib.request.urlopen(url("spec"), timeout=60))
    os.makedirs("work", exist_ok=True)
    downloaded = [(download(i, c), (spec.get("captions") or [])[i] if i < len(spec.get("captions") or []) else "") for i, c in enumerate(spec["clips"])];
    paths = [p for p, _ in downloaded if p]
    captions = [caption for p, caption in downloaded if p]
    mode = edit.audio_mode(spec)
    music = download(0, spec["music_track"], music=True) if mode == "music" and spec.get("music_track") else None
    if spec.get("music_required") and not music:
        raise RuntimeError("A música da pasta não pôde ser aberta; o vídeo não será entregue sem trilha")
    if not paths:
        raise RuntimeError("nenhum vídeo do Drive pôde ser aberto")
    out = os.path.abspath("work/final.mp4")
    base = {"target_seconds": spec.get("target_seconds", 30), "hook": spec.get("hook"), "captions": captions, "music": music,
            "seed": spec.get("seed"), "audio_mode": mode, "music_required": spec.get("music_required", False), "style_variant": spec.get("style_variant", 0),
            "quote": spec.get("quote"), "outro": spec.get("outro"), "brand": spec.get("brand"), "out": out, "preset": "medium"}
    attempts = [{"clips": paths}, {"clips": paths, "simple": True}]
    if len(paths) > 2:
        attempts.append({"clips": paths[:2], "simple": True})
    if len(paths) == 1:
        attempts = [{"clips": paths, "simple": True}]
    attempts.append({"clips": paths[:2], "simple": True, "no_text": True})
    if music and not spec.get("music_required"):
        attempts.append({"clips": paths[:2], "simple": True, "music": None})
    result, last = None, None
    for extra in attempts:
        try:
            result = edit.build({**base, **extra})
            break
        except Exception as e:  # noqa: BLE001
            last = e
            print(f"edit failed ({'simples' if extra.get('simple') else 'completa'}, {len(extra['clips'])} clips): {e}", flush=True)
    if result is None:
        raise last or RuntimeError("edição falhou")
    print(json.dumps(result, ensure_ascii=False), flush=True)
    if os.path.getsize(out) > MAX_BYTES:
        small = os.path.abspath("work/final_small.mp4")
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", out], capture_output=True, text=True, check=True).stdout.strip() or 30)
        kbps = max(800, min(6000, int(MAX_BYTES * 8 * 0.9 / dur / 1000) - 128))  # fits any length under the size limit
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", out, "-c:v", "libx264", "-preset", "medium", "-b:v", f"{kbps}k", "-maxrate", f"{kbps}k", "-bufsize", f"{2 * kbps}k",
                        "-c:a", "aac", "-b:a", "128k", "-map_metadata", "-1", "-map_chapters", "-1", "-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact", "-movflags", "+faststart", small], check=True)
        out = small
    data = open(out, "rb").read()
    print(f"uploading {len(data)} bytes", flush=True)
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url("upload"), data=data, method="POST", headers={"Content-Type": "video/mp4", "Content-Length": str(len(data))})
            print(urllib.request.urlopen(req, timeout=300).read().decode())
            return
        except urllib.error.HTTPError as e:
            last = e
            print(f"upload attempt {attempt + 1}: HTTP {e.code} {e.read()[:200]!r}", flush=True)
            if e.code == 401:
                break  # token already used: the video was accepted before
        except Exception as e:  # noqa: BLE001
            last = e
            print(f"upload attempt {attempt + 1}: {e}", flush=True)
    raise last


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # report to the studio so the routine retries another way
        traceback.print_exc()
        try:
            body = json.dumps({"error": f"{type(e).__name__}: {e}"[:300]}).encode()
            urllib.request.urlopen(urllib.request.Request(url("fail"), data=body, method="POST", headers={"Content-Type": "application/json"}), timeout=30)
        finally:
            sys.exit(1)
