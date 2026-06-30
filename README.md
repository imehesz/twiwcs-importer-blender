# TWIWCS Importer for Blender

Import `.twiwcs` scene archives into Blender as textured billboard planes.

[TWIWCS (Two-Wall Isometric World Terrain Constructor Suit)](https://mehesz.net/sites/@twiwcs/) is a
portable 2D scene format that bundles sprite sheets (PNG, embedded as base64),
TexturePacker frame metadata, and layout/position data into a single `.twiwcs`
JSON file.

This is the Blender counterpart to the Godot editor plugin and the Phaser runtime
loader — same archive, engine-appropriate output. Because Blender is a 3D program,
each placed sprite becomes a **flat plane** (a billboard) with the correct atlas
frame UV-mapped onto it.

## What It Does

When you import a `.twiwcs` file, the addon:

1. **Decodes each embedded base64 PNG sprite sheet** and loads it as a packed
   Blender image (pixels are embedded in the `.blend`, no external file needed).
2. **Creates one shared material per atlas** — an alpha-blended, emission-based
   (flat-lit) shader with `Closest` interpolation for crisp pixels.
3. **Builds a plane per layout object**, sized to the frame's pixel dimensions and
   UV-mapped to that frame's region in the atlas.
4. **Places every plane** under a parent Empty (and optionally its own collection)
   so the whole scene transforms as one unit.

### Coordinate Mapping (2D → 3D)

| TWIWCS (2D screen space) | Blender (3D) |
|--------------------------|--------------|
| X (right)                | +X (right)   |
| Y (down)                 | −Z (up, inverted) |
| `z_index` (draw order)   | −Y depth offset (higher z_index sits in front) |
| `rotation` (degrees)     | rotation about −Y (viewing axis) |
| `scale.x` / `scale.y`    | scale X / Z  |
| `flip_h` / `flip_v`      | negative scale X / Z |

Planes face +Y, so look down the −Y axis (Numpad 1, front view) to see the scene
the way it appears in the 2D editor.

## Files

```
twiwcs-importer-blender/
├── twiwcs_importer.py                # The Blender addon (install this)
├── examples/
│   └── cyberpunk-project-001.twiwcs  # Test archive: 59 frames, 28 placed planes
└── README.md
```

## Installation

1. Open Blender → **Edit > Preferences > Add-ons**.
2. Click **Install...** (top right) and select `twiwcs_importer.py`.
3. Enable the checkbox next to **Import-Export: TWIWCS Importer**.

Requires **Blender 3.0+** (tested API; uses only built-in `bpy`, no dependencies).

## Usage

1. **File > Import > TWIWCS Scene (.twiwcs)**.
2. Pick a `.twiwcs` file (the file browser also shows `.json`).
3. In the import panel (bottom-left of the file browser), optionally adjust:
   - **World Scale** — Blender units per atlas pixel (default `0.01`, so a 300px
     sprite is 3 units tall).
   - **Depth Scale** — Y-offset per `z_index` unit (default `0.001`) that separates
     overlapping sprites so they don't z-fight.
   - **Import into new collection** — group the result under its own collection.
4. Click **Import TWIWCS Scene**. Switch to front view (**Numpad 1**) to see it.

The bundled `examples/cyberpunk-project-001.twiwcs` is a good first test.

## Headless / Scripting

You can also run the importer from Blender's Python console or `--background`:

```python
import bpy
# After enabling the addon, the operator is registered:
bpy.ops.import_scene.twiwcs(filepath="/path/to/scene.twiwcs", world_scale=0.01)

# Or call the function directly:
import twiwcs_importer
root, placed, skipped = twiwcs_importer.import_twiwcs(
    "/path/to/scene.twiwcs", world_scale=0.01, depth_scale=0.001
)
```

```bash
blender --background --python-expr \
  "import bpy; bpy.ops.preferences.addon_enable(module='twiwcs_importer'); \
   bpy.ops.import_scene.twiwcs(filepath='scene.twiwcs')"
```

## TWIWCS File Format

A `.twiwcs` file is a JSON document:

```json
{
  "twiwcs_version": 1,
  "asset_sets": [
    {
      "set_id": 2,
      "filename": "web_upload.png",
      "png_base64": "<base64-encoded PNG>",
      "json_metadata": "<TexturePacker JSON: { frames:[...], meta:{ size:{w,h} } }>"
    }
  ],
  "layout": {
    "objects": [
      {
        "set_id": 2,
        "asset_id": "sprite47",
        "position": { "x": -21.67, "y": -123.74 },
        "scale": { "x": 1, "y": 1 },
        "rotation": 0,
        "flip_h": false,
        "z_index": 877
      }
    ]
  }
}
```

- **asset_sets** — sprite sheets with embedded PNG data and TexturePacker frame
  metadata. The addon reads sheet dimensions from `meta.size`, falling back to the
  PNG's IHDR header. `json_metadata` may be a JSON string or a parsed object, in
  array, `{frames:[]}`, or `{frames:{}}` hash form.
- **layout.objects** — positioned references to frames. `asset_id` matches a frame
  `filename` in the referenced `set_id`.

## Notes & Limitations

- **2D → 3D billboards** — sprites become flat planes facing +Y, not volumetric
  geometry. View from front (−Y) for the intended look.
- **Flat lighting** — the material uses an Emission shader so sprites render at full
  brightness regardless of scene lights (like a 2D engine). Swap the Emission node
  for a Principled BSDF if you want them lit.
- **Pixel filtering** — texture interpolation is `Closest` (crisp). Change to
  `Linear` in the material's Image Texture node for smoothing.
- **No animation** — static planes only.
- **EEVEE/Cycles alpha** — planes use `BLEND` mode; in EEVEE you may want to tweak
  "Show Backface"/"Shadow Mode" on the material for your render settings.

## License

MIT
