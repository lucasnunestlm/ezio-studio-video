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
TRANSITIONS = ["fade", "slideup", "circleopen", "smoothleft", "smoothup", "radial", "slideleft", "dissolve"]
AUTOCUT_TRANSITIONS = ["dissolve", "smoothleft", "smoothup", "fade"]
WATERMARK = "@ezio.luke"


def audio_mode(spec):
    if spec.get("music_required"):
        return "music"
    mode = spec.get("audio_mode")
    if mode in ("original", "music"):
        return mode
    return random.Random(spec.get("seed")).choice(["original", "music"])


def transition_sequence(count, variant, rnd, simple=False):
    pool = ["dissolve", "smoothleft"] if simple else AUTOCUT_TRANSITIONS
    result = []
    for _ in range(count):
        result.append(rnd.choice([tr for tr in pool if not result or tr != result[-1]]))
    return result


def opening_filters(variant):
    # Never start on black; variants differ from the very first visible frame.
    return [[], ["eq=contrast='1.05+0.04*min(t/0.6,1)':eval=frame"],
            ["eq=saturation='1.0+0.12*min(t/0.5,1)':eval=frame"],
            ["unsharp=3:3:0.35:3:3:0"]][variant % 4]


def visual_look(variant, rnd, simple=False):
    """Bounded looks; no fade to black, distortion or unreadable overlays."""
    if simple:
        return ["unsharp=3:3:0.25:3:3:0"]
    looks = [
        ["unsharp=5:5:0.6:5:5:0", "colorbalance=rs=0.02:bs=-0.02", "noise=alls=3:allf=t"],
        ["eq=contrast=1.04:saturation=1.03", "unsharp=3:3:0.4:3:3:0"],
        ["colorbalance=bs=0.025:rh=0.02", "noise=alls=2:allf=t"],
        ["eq=contrast=1.02:brightness=0.008", "unsharp=5:5:0.35:5:5:0"],
    ]
    return looks[variant % 4] + [f"eq=saturation={rnd.uniform(1.02, 1.10):.3f}"]


def music_excerpt(duration, target, rnd):
    # Prefer the middle, skipping the first 30s whenever a full excerpt fits.
    # Short tracks use the latest fitting excerpt; never loop multiple excerpts.
    latest = max(0, duration - target)
    if latest < 30:
        return latest
    middle = latest / 2
    radius = latest * 0.15
    low = min(latest, max(30, middle - radius))
    high = min(latest, max(low, middle + radius))
    return rnd.uniform(low, high)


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
    """Seed-stable AutoCut: 2–4s shots, exact runtime, source-safe excerpts."""
    if not clips or target <= 0:
        raise ValueError("Clips and a positive target duration are required")
    if any(dur <= XF + 0.2 for _, dur, _ in clips):
        raise ValueError("Source clips must be longer than a transition")
    originals = list(clips)
    # Three-second average shots; cycle source order so captions stay attached
    # to their files. Short fallback sources may require additional shots.
    import math
    count = max(1, math.ceil((target - XF) / (3.0 - XF)))
    clips = [originals[i % len(originals)] for i in range(count)]
    while sum(min(4.0, dur - 0.1) for _, dur, _ in clips) - XF * (len(clips) - 1) < target:
        clips.append(originals[len(clips) % len(originals)])
    n = len(clips)
    total_needed = target + XF * (n - 1)
    base = total_needed / n
    capacities = [min(4.0, dur - 0.1) for _, dur, _ in clips]
    minimums = [min(2.0, cap, base) for cap in capacities]
    lengths = [0.0] * n
    order = list(range(n))
    rnd.shuffle(order)
    remaining = total_needed
    for position, i in enumerate(order):
        later = order[position + 1:]
        low = max(minimums[i], remaining - sum(capacities[j] for j in later))
        high = min(capacities[i], remaining - sum(minimums[j] for j in later))
        want = remaining if not later else min(high, max(low, rnd.uniform(base * 0.55, base * 1.45)))
        lengths[i] = want
        remaining -= want
    cuts = []
    used = {}
    for (path, dur, has_audio), want in zip(clips, lengths):
        latest = max(0.0, dur - want - 0.1)
        candidates = [rnd.uniform(0, latest) for _ in range(24)]
        # Prefer unused parts of the file in this montage, without claiming
        # scene understanding or unlimited novelty from finite footage.
        previous = used.setdefault(path, [])
        start = min(candidates, key=lambda s: sum(max(0, min(s + want, end) - max(s, begin)) for begin, end in previous))
        previous.append((start, start + want))
        cuts.append((path, start, want, has_audio))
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


def watermark_filter(workdir):
    """Literal handle, independent of editorial text and visible through fades."""
    path = os.path.join(workdir, "watermark.txt")
    with open(path, "w", encoding="utf-8") as file:
        file.write(WATERMARK)
    font = FONT if os.path.isfile(FONT) else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    return (f"drawtext=fontfile='{esc_path(font)}':textfile='{esc_path(path)}':"
            "fontsize=h*0.021:fontcolor=white@0.85:x=w-text_w-w*0.045:y=h*0.035:"
            "borderw=2:bordercolor=black@0.7")


def build(spec):
    rnd = random.Random(spec.get("seed"))
    variant = int(spec.get("style_variant", rnd.randrange(4))) % 4
    simple = bool(spec.get("simple"))  # plan B: lighter filters when the full edit fails
    mode = audio_mode(spec)
    music = spec.get("music") if mode == "music" else None
    if spec.get("music_required") and not music:
        raise ValueError("Música de fundo obrigatória: nenhuma faixa disponível")
    target = float(spec.get("target_seconds", 30))
    workdir = os.path.dirname(os.path.abspath(spec["out"])) or "."
    clips = [(p, *probe(p)) for p in spec["clips"]]
    cuts = plan_cuts(clips, target, rnd)
    args, fv, fa = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"], [], []
    for i, (path, start, dur, has_audio) in enumerate(cuts):
        args += ["-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", path]
        zoom_limit = rnd.uniform(1.04, 1.10)
        zoom_step = rnd.uniform(0.0006, 0.0012)
        zoom = f"z='min(1+{zoom_step:.6f}*on,{zoom_limit:.3f})'" if rnd.choice([True, False]) else f"z='max({zoom_limit:.3f}-{zoom_step:.6f}*on,1.0)'"
        motion = "" if simple else f"zoompan={zoom}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={W}x{H}:fps={FPS},"
        if is_landscape(path):
            fv.extend(landscape_filters(i, W, H, dur, simple, FPS))
            source = f"[framed{i}]"
            motion = ""
        else:
            source = f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps={FPS},"
        fv.append(f"{source}{motion}"
                  f"format=yuv420p,trim=duration={dur:.3f},setpts=PTS-STARTPTS[v{i}]")
        if has_audio:
            fa.append(f"[{i}:a]aformat=sample_rates=44100:channel_layouts=stereo,atrim=duration={dur:.3f},asetpts=PTS-STARTPTS,volume=0.9[a{i}]")
        else:
            fa.append(f"anullsrc=r=44100:cl=stereo,atrim=duration={dur:.3f}[a{i}]")
    # Transition chain.
    prev_v, prev_a, offset, starts = "v0", "a0", cuts[0][2] - XF, [0.0]
    transitions = transition_sequence(len(cuts) - 1, variant, rnd, simple)
    for i in range(1, len(cuts)):
        tr = transitions[i - 1]
        fv.append(f"[{prev_v}][v{i}]xfade=transition={tr}:duration={XF}:offset={offset:.3f}[x{i}]")
        fa.append(f"[{prev_a}][a{i}]acrossfade=d={XF}[y{i}]")
        starts.append(offset)
        prev_v, prev_a = f"x{i}", f"y{i}"
        offset += cuts[i][2] - XF
    total = offset + XF
    # Overlays: hook, per-clip captions, motivational quote, outro.
    texts = []
    if spec.get("no_text"):  # plan B: omit editorial overlays, but never omit the watermark
        spec = {k: v for k, v in spec.items() if k not in ("hook", "captions", "quote", "outro", "brand")}
    if spec.get("hook"):
        texts.append(drawtext(text_file(workdir, "t_hook.txt", spec["hook"], 18), 0.1, min(3.2, total * 0.52), 84, ["h*0.12", "h*0.18", "h*0.14", "h*0.22"][variant], "white"))
    caps = spec.get("captions") or []
    quote_start, quote_end = total * 0.55, total - 3.0
    source_captions = {clip[0]: cap for clip, cap in zip(clips, caps)}
    for i, cut in enumerate(cuts):
        cap = source_captions.get(cut[0])
        if not cap:
            continue
        s = starts[i] + (0.6 if i else 3.4)
        e = min(starts[i] + cuts[i][2] - 0.4, quote_start - 0.2 if s < quote_start else total - 3.0)
        if e - s >= 1.5 and not (quote_start <= s < quote_end):
            texts.append(drawtext(text_file(workdir, f"t_cap{i}.txt", cap, 22), round(s, 2), round(e, 2), 58, "h*0.70"))
    if spec.get("quote") and quote_end - quote_start >= 1.5:
        texts.append(drawtext(text_file(workdir, "t_quote.txt", f"“{spec['quote']}”", 20), round(quote_start, 2), round(quote_end, 2), 70, "h*0.62", "0xF5C451", box=False))
    if spec.get("outro"):
        texts.append(drawtext(text_file(workdir, "t_outro.txt", spec["outro"], 20), round(total - 2.6, 2), round(total, 2), 76, "(h-text_h)/2", "0xF5C451"))
    look = visual_look(variant, rnd, simple)
    # Frequent AutoCut transitions should not introduce repeated bright flashes.
    bar = [] if simple or variant % 2 else [f"drawbox=x=0:y=ih-14:w='iw*t/{total:.3f}':h=14:color=0xF5C451@0.9:t=fill"]
    ending = [f"fade=t=out:st={max(0, total - 0.6):.3f}:d=0.6"]
    post = ",".join(opening_filters(variant) + look + texts + bar + ending + [watermark_filter(workdir)])
    fv.append(f"[{prev_v}]{post}[vout]")
    # Normalize both sources to the same baseline before applying their gains.
    # Ambient source sound must not suppress the owner's music as if it were speech.
    original_gain = 0.25 if music else 1.0
    fa.append(f"[{prev_a}]afade=t=in:st=0:d=0.3,loudnorm=I=-14:TP=-1.5,volume={original_gain}[orig]")
    mix = ["[orig]"]
    n = len(cuts)
    if music:
        music_duration, has_music_audio = probe(music)
        if not has_music_audio:
            raise ValueError("Selected music has no audio")
        music_start = music_excerpt(music_duration, total, rnd)
        args += ["-ss", f"{music_start:.3f}", "-t", f"{total:.3f}", "-i", music]
        fa.append(f"[{n}:a]aformat=sample_rates=44100:channel_layouts=stereo,asetpts=PTS-STARTPTS,loudnorm=I=-14:TP=-1.5,volume=0.40,apad,atrim=duration={total:.3f},afade=t=in:st=0:d=0.3,afade=t=out:st={total - 0.6:.2f}:d=0.6[mus]")
        mix.append("[mus]")
    if music and spec.get("sfx", True) and not simple:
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
    return {"out": spec["out"], "seconds": round(total, 2), "audio_mode": "music" if music else "original", "cuts": [{"file": os.path.basename(c[0]), "start": round(c[1], 2), "seconds": round(c[2], 2)} for c in cuts]}


if __name__ == "__main__":
    print(json.dumps(build(json.load(open(sys.argv[1], encoding="utf-8"))), ensure_ascii=False))
