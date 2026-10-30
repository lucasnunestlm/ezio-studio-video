#!/usr/bin/env python3
"""Vertical short editor (FFmpeg). Usage: edit.py spec.json

spec = {
  "clips": ["path1", "path2", ...],          # source files, already chosen (unused videos)
  "target_seconds": 30,
  "hook": "texto do gancho (0-3s)",
  "captions": ["legenda do trecho 1", ...],   # one per clip, optional
  "quote": "frase motivacional",               # shown in the second half
  "outro": "Siga @perfil",                     # last 2.5s
  "out": "final.mp4",
  "seed": 123                                  # optional, for reproducible cuts
}
Always outputs 1080x1920 (9:16), 30 fps, H.264 + AAC, ~target_seconds long.
"""
import json, os, random, subprocess, sys, textwrap
from framing import landscape_filters

W, H, FPS, XF = 1080, 1920, 30, 0.6
FONT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "Anton-Regular.ttf")
TRANSITIONS = ["fade", "slideup", "circleopen", "smoothleft", "fadeblack", "radial", "slideleft", "dissolve"]


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", path], capture_output=True, text=True, check=True)
    info = json.loads(out.stdout)
    return float(info["format"]["duration"]), any(s["codec_type"] == "audio" for s in info.get("streams", []))


def is_landscape(path):
    result = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                             "stream=width,height,sample_aspect_ratio:stream_side_data=rotation", "-of", "json", path],
                            capture_output=True, text=True, check=True)
    stream = json.loads(result.stdout)["streams"][0]
    width, height = stream["width"], stream["height"]
    sar = stream.get("sample_aspect_ratio", "1:1").split(":")
    if len(sar) == 2 and all(v.isdigit() for v in sar) and int(sar[1]):
        width *= int(sar[0]) / int(sar[1])
    rotation = next((s.get("rotation", 0) for s in stream.get("side_data_list", []) if "rotation" in s), 0)
    if abs(rotation) % 180 == 90:
        width, height = height, width
    return width > height


def plan_cuts(clips, target, rnd):
    """Random 4-10s piece of each clip so the total (minus crossfades) lands near the target."""
    n = len(clips)
    total_needed = target + XF * (n - 1)
    base = total_needed / n
    cuts = []
    remaining = total_needed
    for i, (path, dur, has_audio) in enumerate(clips):
        left = n - i
        want = remaining if left == 1 else max(4.0, min(max(10.0, base * 1.3), rnd.uniform(base * 0.7, base * 1.3)))
        want = min(want, dur - 0.2, remaining - 4.0 * (left - 1)) if left > 1 else min(want, dur - 0.2)
        want = max(2.0, want)
        start = rnd.uniform(0, max(0.0, dur - want - 0.1))
        cuts.append((path, start, want, has_audio))
        remaining -= want
    return cuts


def esc_path(p):
    return p.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def text_file(workdir, name, text, width):
    path = os.path.join(workdir, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(textwrap.wrap(text.upper(), width)))
    return esc_path(path)


def drawtext(tf, start, end, size, y, color="white", box=True):
    fade = f"if(lt(t,{start}+0.35),(t-{start})/0.35,if(gt(t,{end}-0.35),({end}-t)/0.35,1))"
    b = ":box=1:boxcolor=black@0.55:boxborderw=24" if box else ":borderw=5:bordercolor=black@0.85"
    return (f"drawtext=fontfile='{esc_path(FONT)}':textfile='{tf}':fontsize={size}:fontcolor={color}:line_spacing=10:text_align=C"
            f":x=(w-text_w)/2:y={y}{b}:alpha='{fade}':enable='between(t,{start},{end})'")


def build(spec):
    rnd = random.Random(spec.get("seed"))
    simple = bool(spec.get("simple"))  # plan B: lighter filters when the full edit fails
    target = float(spec.get("target_seconds", 30))
    workdir = os.path.dirname(os.path.abspath(spec["out"])) or "."
    clips = [(p, *probe(p)) for p in spec["clips"]]
    cuts = plan_cuts(clips, target, rnd)
    args, fv, fa = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"], [], []
    for i, (path, start, dur, has_audio) in enumerate(cuts):
        args += ["-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", path]
        zoom = "z='min(1+0.0012*on,1.10)'" if i % 2 == 0 else "z='max(1.10-0.0012*on,1.0)'"
        motion = "" if simple else f"zoompan={zoom}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={W}x{H}:fps={FPS},"
        if is_landscape(path):
            fv.extend(landscape_filters(i, W, H, dur, simple, FPS))
            source = f"[framed{i}]"
            motion = ""
        else:
            source = f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps={FPS},"
        fv.append(f"{source}{motion}"
                  f"eq=contrast=1.08:saturation=1.15:brightness=0.01,format=yuv420p,trim=duration={dur:.3f},setpts=PTS-STARTPTS[v{i}]")
        if has_audio:
            fa.append(f"[{i}:a]aformat=sample_rates=44100:channel_layouts=stereo,atrim=duration={dur:.3f},asetpts=PTS-STARTPTS,volume=0.9[a{i}]")
        else:
            fa.append(f"anullsrc=r=44100:cl=stereo,atrim=duration={dur:.3f}[a{i}]")
    # Transition chain.
    prev_v, prev_a, offset, starts = "v0", "a0", cuts[0][2] - XF, [0.0]
    for i in range(1, len(cuts)):
        tr = "fade" if simple else TRANSITIONS[(i - 1 + rnd.randrange(len(TRANSITIONS))) % len(TRANSITIONS)]
        fv.append(f"[{prev_v}][v{i}]xfade=transition={tr}:duration={XF}:offset={offset:.3f}[x{i}]")
        fa.append(f"[{prev_a}][a{i}]acrossfade=d={XF}[y{i}]")
        starts.append(offset)
        prev_v, prev_a = f"x{i}", f"y{i}"
        offset += cuts[i][2] - XF
    total = offset + XF
    # Overlays: hook, per-clip captions, motivational quote, outro.
    texts = []
    if spec.get("no_text"):  # last-resort plan B: FFmpeg without text support still delivers the edited video
        spec = {k: v for k, v in spec.items() if k not in ("hook", "captions", "quote", "outro", "brand")}
    if spec.get("hook"):
        texts.append(drawtext(text_file(workdir, "t_hook.txt", spec["hook"], 18), 0.2, 3.2, 84, "h*0.12", "white"))
    caps = spec.get("captions") or []
    quote_start, quote_end = total * 0.55, total - 3.0
    for i, cap in enumerate(caps[: len(cuts)]):
        s = starts[i] + (0.6 if i else 3.4)
        e = min(starts[i] + cuts[i][2] - 0.4, quote_start - 0.2 if s < quote_start else total - 3.0)
        if e - s >= 1.5 and not (quote_start <= s < quote_end):
            texts.append(drawtext(text_file(workdir, f"t_cap{i}.txt", cap, 22), round(s, 2), round(e, 2), 58, "h*0.70"))
    if spec.get("quote"):
        texts.append(drawtext(text_file(workdir, "t_quote.txt", f"“{spec['quote']}”", 20), round(quote_start, 2), round(quote_end, 2), 70, "h*0.62", "0xF5C451", box=False))
    if spec.get("outro"):
        texts.append(drawtext(text_file(workdir, "t_outro.txt", spec["outro"], 20), round(total - 2.6, 2), round(total, 2), 76, "(h-text_h)/2", "0xF5C451"))
    if spec.get("brand"):
        # Discreet signature (vinheta) during the whole video, top-right.
        bf = text_file(workdir, "t_brand.txt", spec["brand"], 40)
        texts.append(f"drawtext=fontfile='{esc_path(FONT)}':textfile='{bf}':fontsize=40:fontcolor=0xF5C451@0.75:x=w-text_w-48:y=64:borderw=3:bordercolor=black@0.6:enable='between(t,3.2,{total - 2.6:.2f})'")
    look = ["vignette=PI/5"]
    if not simple:
        # Full edit: crisper image, warm cinematic grade, light film grain, a quick flash on each cut and a retention progress bar.
        look = ["unsharp=5:5:0.6:5:5:0.0", "colorbalance=rs=0.03:gs=0.0:bs=-0.04:rh=0.02:bh=-0.03", "vignette=PI/5", "noise=alls=5:allf=t"]
        look += [f"drawbox=x=0:y=0:w=iw:h=ih:color=white@0.28:t=fill:enable='between(t,{st:.2f},{st + 0.09:.2f})'" for st in [s + XF / 2 for s in starts[1:]]]
    bar = [] if simple else [f"drawbox=x=0:y=ih-14:w='iw*t/{total:.3f}':h=14:color=0xF5C451@0.9:t=fill"]
    post = ",".join(look + texts + bar + [f"fade=t=in:st=0:d=0.4,fade=t=out:st={total - 0.5:.2f}:d=0.5"])
    fv.append(f"[{prev_v}]{post}[vout]")
    # Sound design: original audio + low background music (ducked under speech) + subtle whoosh on each cut + soft impact on the hook.
    fa.append(f"[{prev_a}]afade=t=in:st=0:d=0.3,volume=1.0[orig]")
    mix = ["[orig]"]
    music = spec.get("music")
    n = len(cuts)
    if music:
        args += ["-stream_loop", "-1", "-i", music]
        fa.append(f"[{n}:a]aformat=sample_rates=44100:channel_layouts=stereo,atrim=duration={total:.3f},volume=0.16,afade=t=in:st=0:d=1.5,afade=t=out:st={total - 2.0:.2f}:d=2.0[mus]")
    else:
        # Cinematic drone generated locally when the owner has no music file: low, slow and quiet.
        fa.append(f"aevalsrc='0.06*(sin(2*PI*110*t)+0.7*sin(2*PI*164.81*t)+0.5*sin(2*PI*220*t))*(0.65+0.35*sin(2*PI*0.15*t))|0.06*(sin(2*PI*110.4*t)+0.7*sin(2*PI*165.2*t)+0.5*sin(2*PI*219.6*t))*(0.65+0.35*sin(2*PI*0.15*t))':s=44100:d={total:.3f},lowpass=f=900,volume=0.55,afade=t=in:st=0:d=2,afade=t=out:st={total - 2.0:.2f}:d=2.0[mus]")
    fa.append("[orig]asplit=2[origmix][sc]")
    mix = ["[origmix]"]
    fa.append("[mus][sc]sidechaincompress=threshold=0.05:ratio=6:attack=20:release=400[duck]")
    mix.append("[duck]")
    if spec.get("sfx", True) and not simple:
        fa.append("aevalsrc='0.9*sin(2*PI*(70-40*t)*t)*exp(-5*t)':s=44100:d=1.0,aformat=channel_layouts=stereo,volume=0.55[boom]")
        mix.append("[boom]")
        for k, st in enumerate(starts[1:], 1):
            delay = int(max(0.0, st - 0.15) * 1000)
            fa.append(f"anoisesrc=d=0.8:c=pink:r=44100:a=0.5,highpass=f=500,lowpass=f=4000,afade=t=in:st=0:d=0.45,afade=t=out:st=0.45:d=0.35,aformat=channel_layouts=stereo,volume=0.18,adelay={delay}|{delay}[wh{k}]")
            mix.append(f"[wh{k}]")
    fa.append(f"{''.join(mix)}amix=inputs={len(mix)}:normalize=0:duration=first,afade=t=out:st={total - 0.6:.2f}:d=0.6,loudnorm=I=-14:TP=-1.5[aout]")
    args += ["-filter_complex", ";".join(fv + fa), "-map", "[vout]", "-map", "[aout]",
             "-c:v", "libx264", "-preset", spec.get("preset", "veryfast"), "-crf", str(spec.get("crf", 21)), "-maxrate", spec.get("maxrate", "9M"), "-bufsize", "18M", "-pix_fmt", "yuv420p", "-r", str(FPS),
             "-c:a", "aac", "-b:a", "160k", "-map_metadata", "-1", "-map_chapters", "-1", "-metadata", "title=", "-metadata", "encoder=", "-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact", "-movflags", "+faststart", "-t", f"{total:.3f}", spec["out"]]
    subprocess.run(args, check=True)
    return {"out": spec["out"], "seconds": round(total, 2), "cuts": [{"file": os.path.basename(c[0]), "start": round(c[1], 2), "seconds": round(c[2], 2)} for c in cuts]}


if __name__ == "__main__":
    print(json.dumps(build(json.load(open(sys.argv[1], encoding="utf-8"))), ensure_ascii=False))
