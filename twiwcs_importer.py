# SPDX-License-Identifier: MIT
"""
TWIWCS Importer for Blender
---------------------------
Imports `.twiwcs` scene archives into Blender as textured billboard planes.

TWIWCS (The World Is What You Call It) is a portable 2D scene format that bundles
sprite sheets (PNG, embedded as base64), TexturePacker frame metadata, and
layout/position data into a single `.twiwcs` JSON file.

Because Blender is a 3D program, this importer maps the 2D scene onto a vertical
plane: each placed sprite becomes a flat plane (a "billboard") with the correct
atlas frame UV-mapped onto it. The TWIWCS X/Y layout maps to Blender's X (right)
and Z (up); `z_index` becomes a small Y-depth offset so overlapping sprites keep
their draw order without z-fighting.

This is the Blender counterpart to the Godot editor plugin and the Phaser runtime
loader — same archive format, engine-appropriate output.

Install: Edit > Preferences > Add-ons > Install... and pick this file (or the
zipped folder). Then enable "Import-Export: TWIWCS Importer".
Use: File > Import > TWIWCS Scene (.twiwcs)
"""

bl_info = {
    "name": "TWIWCS Importer",
    "author": "imehesz, Hermes Agent",
    "version": (1, 0, 0),
    "blender": (3, 0, 0),
    "location": "File > Import > TWIWCS Scene (.twiwcs)",
    "description": "Import .twiwcs scene archives as textured billboard planes.",
    "category": "Import-Export",
}

import base64
import json
import os
import struct
import tempfile

import bpy
from bpy.props import StringProperty, FloatProperty, BoolProperty
from bpy_extras.io_utils import ImportHelper


# ── PNG helpers ────────────────────────────────────────────────

def _png_size(png_bytes):
    """Read width/height from a PNG IHDR chunk without a full decode."""
    if len(png_bytes) < 24 or png_bytes[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    w, h = struct.unpack(">II", png_bytes[16:24])
    return w, h


def _write_temp_png(png_bytes, name, out_dir):
    """Write decoded PNG bytes to disk so Blender can load it as an image."""
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in name) or "sheet.png"
    if not safe.lower().endswith(".png"):
        safe += ".png"
    path = os.path.join(out_dir, safe)
    with open(path, "wb") as f:
        f.write(png_bytes)
    return path


# ── Frame metadata parsing ─────────────────────────────────────

def _parse_frames(json_metadata):
    """
    Normalize TexturePacker metadata into (frames_list, sheet_size).
    Handles JSON string or dict; array form, {frames:[]} and {frames:{}} hash form.
    """
    meta = json_metadata
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except Exception:
            return [], None
    if meta is None:
        return [], None

    sheet_size = None
    if isinstance(meta, dict):
        m = meta.get("meta", {})
        if isinstance(m, dict) and isinstance(m.get("size"), dict):
            sheet_size = (m["size"].get("w"), m["size"].get("h"))

    if isinstance(meta, list):
        return meta, sheet_size
    frames = meta.get("frames") if isinstance(meta, dict) else None
    if isinstance(frames, list):
        return frames, sheet_size
    if isinstance(frames, dict):
        out = []
        for name, fr in frames.items():
            entry = dict(fr)
            entry["filename"] = name
            out.append(entry)
        return out, sheet_size
    return [], sheet_size


# ── Core import ────────────────────────────────────────────────

class TwiwcsImportError(Exception):
    pass


def _load_archive(filepath):
    with open(filepath, "r", encoding="utf-8") as f:
        return json.load(f)


def _build_set_lookup(archive, tmp_dir):
    """
    For each asset_set: decode its PNG, load a Blender image, build a frame map.
    Returns: { set_id: { "image": bpy.Image, "sheet": (w,h),
                         "frames": { asset_id: {x,y,w,h} } } }
    """
    sets = {}
    for index, asset in enumerate(archive.get("asset_sets", [])):
        set_id = asset.get("set_id", index)
        filename = asset.get("filename") or ("set_%s.png" % set_id)
        b64 = asset.get("png_base64", "")
        if not b64:
            print("[TWIWCS] asset_set %s has no png_base64 — skipping" % set_id)
            continue

        if b64.startswith("data:"):
            b64 = b64.split(",", 1)[-1]
        png_bytes = base64.b64decode(b64)

        png_path = _write_temp_png(png_bytes, filename, tmp_dir)
        image = bpy.data.images.load(png_path, check_existing=True)
        image.pack()  # embed pixels in the .blend so the temp file isn't needed later

        frames_list, sheet_size = _parse_frames(asset.get("json_metadata", ""))
        if sheet_size is None or not all(sheet_size):
            sheet_size = _png_size(png_bytes) or (image.size[0], image.size[1])

        frame_map = {}
        for fr in frames_list:
            fname = fr.get("filename", "")
            box = fr.get("frame", fr) if isinstance(fr, dict) else {}
            if fname and box:
                frame_map[fname] = {
                    "x": int(box.get("x", 0)),
                    "y": int(box.get("y", 0)),
                    "w": int(box.get("w", 0)),
                    "h": int(box.get("h", 0)),
                }

        sets[set_id] = {"image": image, "sheet": sheet_size, "frames": frame_map}
        print("[TWIWCS] set %s: %d frames, sheet %sx%s" %
              (set_id, len(frame_map), sheet_size[0], sheet_size[1]))
    return sets


def _get_or_make_material(image):
    """One shared material per atlas image (alpha-blended, unlit-ish emission)."""
    mat_name = "TWIWCS_%s" % image.name
    mat = bpy.data.materials.get(mat_name)
    if mat is not None:
        return mat

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    mat.blend_method = "BLEND"
    nt = mat.node_tree
    nt.nodes.clear()

    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.interpolation = "Closest"  # crisp pixels; change to 'Linear' for smooth
    tex.location = (-600, 0)

    # Emission keeps sprites flat-lit (like a 2D engine). Mix with transparency by alpha.
    emit = nt.nodes.new("ShaderNodeEmission")
    emit.location = (-300, 100)
    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    transp.location = (-300, -100)
    mix = nt.nodes.new("ShaderNodeMixShader")
    mix.location = (0, 0)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (300, 0)

    nt.links.new(tex.outputs["Color"], emit.inputs["Color"])
    nt.links.new(tex.outputs["Alpha"], mix.inputs["Fac"])
    nt.links.new(transp.outputs["BSDF"], mix.inputs[1])
    nt.links.new(emit.outputs["Emission"], mix.inputs[2])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    return mat


def _make_plane(name, frame, sheet, image, world_scale):
    """
    Create a plane sized to the frame's pixel dimensions (scaled), UV-mapped to the
    frame's region in the atlas, with the atlas material assigned.
    """
    fw, fh = frame["w"], frame["h"]
    sw, sh = sheet
    if fw <= 0 or fh <= 0 or sw <= 0 or sh <= 0:
        return None

    # Plane dimensions in Blender units: pixels * world_scale.
    half_w = (fw * world_scale) / 2.0
    half_h = (fh * world_scale) / 2.0

    mesh = bpy.data.meshes.new(name)
    # Vertices on the X/Z plane (faces +Y), centered on origin.
    verts = [
        (-half_w, 0.0, -half_h),
        ( half_w, 0.0, -half_h),
        ( half_w, 0.0,  half_h),
        (-half_w, 0.0,  half_h),
    ]
    faces = [(0, 1, 2, 3)]
    mesh.from_pydata(verts, [], faces)
    mesh.update()

    # UV mapping to the frame region. PNG/atlas Y is top-down; Blender UV is bottom-up.
    u0 = frame["x"] / sw
    u1 = (frame["x"] + fw) / sw
    v_top = 1.0 - (frame["y"] / sh)
    v_bot = 1.0 - ((frame["y"] + fh) / sh)

    uv_layer = mesh.uv_layers.new(name="UVMap")
    # Loop order matches face vert order (0,1,2,3) = BL, BR, TR, TL of the plane.
    uvs = [(u0, v_bot), (u1, v_bot), (u1, v_top), (u0, v_top)]
    for i, loop in enumerate(mesh.loops):
        uv_layer.data[loop.index].uv = uvs[i]

    mesh.materials.append(_get_or_make_material(image))

    obj = bpy.data.objects.new(name, mesh)
    return obj


def import_twiwcs(filepath, world_scale=0.01, depth_scale=0.001, link_to_collection=True):
    """
    Main entry point. Returns the parent Empty object holding all sprite planes.
    - world_scale: Blender units per atlas pixel (0.01 → a 300px sprite is 3 units tall).
    - depth_scale: Blender units of Y-offset per z_index unit (separates overlaps).
    """
    archive = _load_archive(filepath)

    tmp_dir = tempfile.mkdtemp(prefix="twiwcs_")
    sets = _build_set_lookup(archive, tmp_dir)
    if not sets:
        raise TwiwcsImportError("No usable asset_sets found in archive.")

    project_name = archive.get("project_name") or os.path.splitext(os.path.basename(filepath))[0]

    # Parent Empty so the whole import moves/rotates/scales as one.
    root = bpy.data.objects.new("TWIWCS_%s" % project_name, None)
    root.empty_display_type = "PLAIN_AXES"
    root.empty_display_size = 1.0

    coll = bpy.context.scene.collection
    if link_to_collection:
        new_coll = bpy.data.collections.new("TWIWCS_%s" % project_name)
        coll.children.link(new_coll)
        coll = new_coll
    coll.objects.link(root)

    layout = archive.get("layout", {})
    objects = layout.get("objects", [])
    # Sort by z_index so creation order is stable / readable.
    objects = sorted(objects, key=lambda o: o.get("z_index", 0))

    placed, skipped = 0, 0
    for i, obj in enumerate(objects):
        set_id = obj.get("set_id")
        asset_id = obj.get("asset_id", "")
        s = sets.get(set_id)
        if not s or asset_id not in s["frames"]:
            skipped += 1
            print("[TWIWCS] no frame '%s' in set %s — skipping" % (asset_id, set_id))
            continue

        frame = s["frames"][asset_id]
        name = "%s_%d" % (asset_id or "sprite", i)
        plane = _make_plane(name, frame, s["sheet"], s["image"], world_scale)
        if plane is None:
            skipped += 1
            continue

        pos = obj.get("position", {}) or {}
        scl = obj.get("scale", {}) or {}
        px = float(pos.get("x", 0)) * world_scale
        # TWIWCS Y grows downward (screen space) → invert for Blender Z (up).
        pz = -float(pos.get("y", 0)) * world_scale
        # z_index → small Y depth so higher z_index sits slightly in front.
        py = -float(obj.get("z_index", 0)) * depth_scale

        plane.location = (px, py, pz)
        plane.scale = (float(scl.get("x", 1.0)), 1.0, float(scl.get("y", 1.0)))
        # rotation about the viewing axis (Y) — TWIWCS rotation is in degrees.
        import math
        rot = float(obj.get("rotation", 0))
        plane.rotation_euler = (0.0, -math.radians(rot), 0.0)
        if obj.get("flip_h"):
            plane.scale.x *= -1
        if obj.get("flip_v"):
            plane.scale.z *= -1

        plane.parent = root
        coll.objects.link(plane)
        placed += 1

    print("[TWIWCS] import complete: %d planes placed, %d skipped" % (placed, skipped))
    return root, placed, skipped


# ── Blender operator + menu ────────────────────────────────────

class IMPORT_OT_twiwcs(bpy.types.Operator, ImportHelper):
    """Import a .twiwcs scene archive as textured planes"""
    bl_idname = "import_scene.twiwcs"
    bl_label = "Import TWIWCS Scene"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".twiwcs"
    filter_glob: StringProperty(default="*.twiwcs;*.json", options={"HIDDEN"})

    world_scale: FloatProperty(
        name="World Scale",
        description="Blender units per atlas pixel",
        default=0.01, min=0.0001, max=10.0,
    )
    depth_scale: FloatProperty(
        name="Depth Scale",
        description="Y-depth offset per z_index unit (separates overlapping sprites)",
        default=0.001, min=0.0, max=1.0,
    )
    own_collection: BoolProperty(
        name="Import into new collection",
        description="Group all imported planes under a new collection",
        default=True,
    )

    def execute(self, context):
        try:
            root, placed, skipped = import_twiwcs(
                self.filepath,
                world_scale=self.world_scale,
                depth_scale=self.depth_scale,
                link_to_collection=self.own_collection,
            )
        except Exception as e:
            self.report({"ERROR"}, "TWIWCS import failed: %s" % e)
            return {"CANCELLED"}
        self.report({"INFO"}, "TWIWCS: %d planes placed, %d skipped" % (placed, skipped))
        return {"FINISHED"}


def menu_func_import(self, context):
    self.layout.operator(IMPORT_OT_twiwcs.bl_idname, text="TWIWCS Scene (.twiwcs)")


_classes = (IMPORT_OT_twiwcs,)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(menu_func_import)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(menu_func_import)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
