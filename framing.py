"""Context-preserving landscape framing; no semantic subject detection."""
import math


def landscape_frame(width, height, output_width, output_height, seconds, duration, simple=False):
    """Fit the entire scene, approach smoothly, then return without cropping."""
    progress = max(0.0, min(1.0, seconds / max(duration, 0.001)))
    size = 1.0 if simple else 0.82 + 0.18 * math.sin(math.pi * progress) ** 2
    fit = min(output_width / width, output_height / height) * size
    return int(width * fit) // 2 * 2, int(height * fit) // 2 * 2


def landscape_filters(index, width, height, duration, simple, fps):
    """Blurred context behind an uncropped foreground; all dimensions even."""
    size = "1" if simple else f"(0.82+0.18*pow(sin(PI*t/{duration:.6f}),2))"
    return [
        f"[{index}:v]setsar=1,fps={fps},split=2[bgsrc{index}][fgsrc{index}]",
        f"[bgsrc{index}]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},gblur=sigma=28,eq=brightness=-0.12[bg{index}]",
        f"[fgsrc{index}]scale=w='trunc(iw*min({width}/iw,{height}/ih)*{size}/2)*2':h='trunc(ih*min({width}/iw,{height}/ih)*{size}/2)*2':eval=frame[fg{index}]",
        f"[bg{index}][fg{index}]overlay=x=(W-w)/2:y=(H-h)/2:eval=frame:shortest=1[framed{index}]",
    ]