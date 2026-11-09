"""Deterministic geometry layout and decoded output checks (not anatomical AI QA)."""
import math

WIDTH, HEIGHT, FPS = 1080, 1920, 30

def object_radius(item):
    # Bounds every allowed primitive through its complete Z rotation.
    return item["scale"] * {"cube": math.sqrt(3), "torus": 1.3,
                            "cone": math.sqrt(2), "cylinder": math.sqrt(2),
                            "sphere": 1}[item["shape"]]

def safe_layout(objects):
    """Keep rigid shapes separate; simplify conflicting placement without morphing."""
    result = []
    for original in objects:
        item = dict(original)
        radius = object_radius(item)
        if any(math.dist((item["x"], item["y"], item["z"]),
                         (p["x"], p["y"], p["z"])) < radius + object_radius(p) + 0.2
               for p in result):
            item["x"] = max((p["x"] + object_radius(p) for p in result), default=0) + radius + 0.2
        result.append(item)
    return result

def sample_frames(total):
    return sorted({1, total, *range(1, total + 1, FPS * 2)})

def verify_video(probe, duration):
    streams = probe.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    if (video.get("width"), video.get("height"), video.get("avg_frame_rate"), video.get("codec_name")) != (WIDTH, HEIGHT, "30/1", "h264"):
        raise ValueError("Formato renderizado incompatível com 1080×1920/30 FPS")
    if audio.get("codec_name") != "aac":
        raise ValueError("Narração AAC ausente")
    if abs(float(probe.get("format", {}).get("duration", 0)) - duration) > 0.15:
        raise ValueError("Duração renderizada incorreta")
    return {"width": WIDTH, "height": HEIGHT, "fps": FPS, "format_verified": True}