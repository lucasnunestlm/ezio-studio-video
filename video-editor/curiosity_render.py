"""Controlled Blender scenes: JSON primitives only, never execute AI code."""
import argparse
import json
import math
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from curiosity_quality import WIDTH, HEIGHT, FPS, object_radius, safe_layout, sample_frames

PALETTE = {"gold": (0.95, 0.63, 0.13, 1), "red": (0.85, 0.13, 0.22, 1),
           "green": (0.15, 0.65, 0.35, 1), "blue": (0.1, 0.5, 0.85, 1), "white": (0.94, 0.95, 0.96, 1)}
SHAPES = ("sphere", "cube", "cone", "torus", "cylinder")

def validate_scene(scene):
    if not isinstance(scene.get("objects"), list) or not 1 <= len(scene["objects"]) <= 8:
        raise ValueError("Objetos fora do limite")
    for item in scene["objects"]:
        if item.get("shape") not in SHAPES or item.get("color") not in PALETTE:
            raise ValueError("Forma ou cor não suportada")
        for key, limit in (("x", 3), ("y", 2), ("z", 2)):
            number = item.get(key)
            if not isinstance(number, (float, int)) or not math.isfinite(number) or abs(number) > limit:
                raise ValueError("Posição fora do limite")
        if not isinstance(item.get("scale"), (float, int)) or not 0.2 <= item["scale"] <= 2:
            raise ValueError("Escala fora do limite")
    return scene

def render(spec_path, output, duration):
    import bpy
    from mathutils import Vector
    spec = json.loads(Path(spec_path).read_text())
    scenes = [{**s, "objects": safe_layout(validate_scene(s)["objects"])} for s in spec["scenes"]]
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x, scene.render.resolution_y = WIDTH, HEIGHT
    scene.render.resolution_percentage = 100
    scene.render.fps = FPS
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "MATERIAL"
    scene.display.shading.show_shadows = True
    scene.display.shading.show_cavity = True
    scene.display.shading.background_type = "WORLD"
    scene.world.color = (0.025, 0.04, 0.055)
    bpy.ops.object.camera_add(location=(7, -12, 7))
    camera = bpy.context.object
    camera.rotation_euler = (Vector((0, 0, 0)) - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.type = "ORTHO"
    # Project conservative bounding spheres into the fixed camera plane.
    right, up = camera.rotation_euler.to_matrix().col[0], camera.rotation_euler.to_matrix().col[1]
    all_items = [item for s in scenes for item in s["objects"]]
    projected = [(Vector((i["x"], i["y"], i["z"])), object_radius(i)) for i in all_items]
    left = min(p.dot(right) - r for p, r in projected)
    right_edge = max(p.dot(right) + r for p, r in projected)
    bottom = min(p.dot(up) - r for p, r in projected)
    top = max(p.dot(up) + r for p, r in projected)
    camera.location += right * ((left + right_edge) / 2) + up * ((bottom + top) / 2)
    camera.data.sensor_fit = "VERTICAL"
    camera.data.ortho_scale = max((right_edge - left) * HEIGHT / WIDTH, top - bottom) * 1.3
    scene.camera = camera
    total = max(FPS, round(duration * FPS))
    meshes, materials, invariants = {}, {}, []
    for index, description in enumerate(scenes):
        start = int(index * total / len(scenes)) + 1
        end = int((index + 1) * total / len(scenes))
        for number, item in enumerate(description["objects"]):
            shape = item["shape"]
            pos = (item["x"], item["y"], item["z"])
            if shape == "sphere": bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, location=pos)
            elif shape == "cube": bpy.ops.mesh.primitive_cube_add(location=pos)
            elif shape == "cone": bpy.ops.mesh.primitive_cone_add(vertices=16, location=pos)
            elif shape == "torus": bpy.ops.mesh.primitive_torus_add(major_segments=24, minor_segments=8, location=pos)
            else: bpy.ops.mesh.primitive_cylinder_add(vertices=16, location=pos)
            obj = bpy.context.object
            # Share immutable geometry/materials across shots instead of rebuilding identities.
            if shape in meshes:
                fresh = obj.data
                obj.data = meshes[shape]
                bpy.data.meshes.remove(fresh)
            else:
                meshes[shape] = obj.data
            obj.scale = (item["scale"],) * 3
            if item["color"] not in materials:
                material = bpy.data.materials.new(item["color"])
                material.diffuse_color = PALETTE[item["color"]]
                materials[item["color"]] = material
            if not obj.data.materials:
                obj.data.materials.append(materials[item["color"]])
            obj.material_slots[0].link = "OBJECT"
            obj.material_slots[0].material = materials[item["color"]]
            invariants.append((obj, obj.data, tuple(obj.scale)))
            obj.hide_render = True
            obj.keyframe_insert(data_path="hide_render", frame=max(0, start - 1))
            obj.hide_render = False
            obj.keyframe_insert(data_path="hide_render", frame=start)
            obj.hide_render = True
            obj.keyframe_insert(data_path="hide_render", frame=end + 1)
            obj.rotation_euler[2] = index * 0.5
            obj.keyframe_insert(data_path="rotation_euler", frame=start)
            obj.rotation_euler[2] += 0.6 if index % 2 else -0.6
            obj.keyframe_insert(data_path="rotation_euler", frame=end)
    scene.frame_start, scene.frame_end = 1, total
    # PNG sequence is supported across Blender versions, unlike changing FFmpeg bindings.
    scene.render.image_settings.file_format = "PNG"
    Path(output).mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(Path(output).resolve() / "frame-")
    # Render reference samples first; mechanical checks are not a claim of anatomical inspection.
    preview = Path(output).resolve().parent / "inspection"
    preview.mkdir(parents=True, exist_ok=True)
    for frame in sorted(set(sample_frames(total) + [round(total / 2)])):
        scene.frame_set(frame)
        for obj, mesh, scale in invariants:
            if obj.data != mesh or any(abs(a - b) > 1e-6 for a, b in zip(obj.scale, scale)):
                raise ValueError("Geometria ou proporção alterada durante a animação")
        scene.render.filepath = str(preview / f"sample-{frame:04d}.png")
        bpy.ops.render.render(write_still=True)
    scene.render.filepath = str(Path(output).resolve() / "frame-")
    bpy.ops.render.render(animation=True)

if __name__ == "__main__":
    import sys
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--duration", required=True, type=float)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    render(args.spec, args.out, args.duration)