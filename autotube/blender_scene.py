"""Runs INSIDE Blender: builds one animated scene in 3D and renders it as PNG frames.

    blender -b --factory-startup -P autotube/blender_scene.py -- spec.json

(or, for testing, `python autotube/blender_scene.py -- spec.json` with the `bpy` module installed).

The spec is the same per-scene vocabulary the 2D engine draws (anim_spec.py): setting, action, mood, props,
callout, others. So the script writer does not change: a 3D scene is a different way of drawing the same story.
The look stays the channel's own: a glossy pitch-black figure with big white eyes ("you"), now in lit 3D sets,
with 3D icons popping in and an extruded callout. Only the standard library and bpy are used here, because
Blender's own Python has nothing else installed.

The spec (JSON): {"scene": {...}, "frames": int, "fps": int, "width": int, "height": int, "seed": int,
"index": int, "out_dir": str, "engine": "eevee" | "workbench" | "cycles", "samples": int, "font": str | null}
Frames are written as out_dir/frame_0001.png ... and AutoTube encodes them with FFmpeg.
"""
from __future__ import annotations

import json
import math
import random
import sys
from pathlib import Path

import bpy

# ------------------------------------------------------------------ the look of each place
# sky (top, horizon), ground colour or None (no ground: floating), stars, set pieces
SETS = {
    "space":           dict(sky=((0.004, 0.006, 0.02), (0.02, 0.03, 0.09)), ground=None, stars=True, extra="earth"),
    "void":            dict(sky=((0.01, 0.01, 0.025), (0.05, 0.04, 0.10)), ground=(0.03, 0.03, 0.05), stars=False, extra=None),
    "moon":            dict(sky=((0.003, 0.004, 0.012), (0.02, 0.02, 0.05)), ground=(0.32, 0.32, 0.33), stars=True, extra="moon"),
    "launch_pad":      dict(sky=((0.05, 0.10, 0.30), (0.75, 0.45, 0.25)), ground=(0.20, 0.20, 0.21), stars=False, extra="tower"),
    "mission_control": dict(sky=((0.01, 0.02, 0.05), (0.03, 0.06, 0.12)), ground=(0.05, 0.06, 0.09), stars=False, extra="screens"),
    "city":            dict(sky=((0.04, 0.05, 0.20), (0.60, 0.35, 0.45)), ground=(0.12, 0.12, 0.14), stars=False, extra="skyline"),
    "room":            dict(sky=((0.55, 0.45, 0.38), (0.70, 0.60, 0.50)), ground=(0.35, 0.24, 0.16), stars=False, extra="interior"),
    "office":          dict(sky=((0.55, 0.60, 0.66), (0.75, 0.78, 0.80)), ground=(0.30, 0.32, 0.36), stars=False, extra="interior"),
    "classroom":       dict(sky=((0.50, 0.62, 0.55), (0.75, 0.80, 0.70)), ground=(0.40, 0.30, 0.20), stars=False, extra="board"),
    "lab":             dict(sky=((0.70, 0.80, 0.85), (0.88, 0.93, 0.95)), ground=(0.75, 0.78, 0.80), stars=False, extra="interior"),
    "hospital":        dict(sky=((0.70, 0.85, 0.82), (0.90, 0.95, 0.94)), ground=(0.80, 0.85, 0.85), stars=False, extra="interior"),
    "park":            dict(sky=((0.20, 0.45, 0.85), (0.70, 0.85, 0.95)), ground=(0.18, 0.45, 0.15), stars=False, extra="trees"),
    "mountains":       dict(sky=((0.15, 0.35, 0.75), (0.75, 0.85, 0.95)), ground=(0.30, 0.38, 0.25), stars=False, extra="peaks"),
    "sea":             dict(sky=((0.15, 0.40, 0.80), (0.75, 0.88, 0.97)), ground=(0.02, 0.18, 0.40), stars=False, extra="horizon"),
    "ship_deck":       dict(sky=((0.15, 0.35, 0.70), (0.70, 0.82, 0.92)), ground=(0.28, 0.30, 0.32), stars=False, extra="horizon"),
    "airbase":         dict(sky=((0.25, 0.45, 0.80), (0.85, 0.80, 0.70)), ground=(0.26, 0.26, 0.27), stars=False, extra="hangar"),
    "desert":          dict(sky=((0.30, 0.55, 0.90), (0.95, 0.80, 0.55)), ground=(0.80, 0.60, 0.33), stars=False, extra="dunes"),
    "ice":             dict(sky=((0.40, 0.60, 0.85), (0.85, 0.92, 0.98)), ground=(0.85, 0.92, 0.98), stars=False, extra="peaks"),
    "underwater":      dict(sky=((0.00, 0.05, 0.15), (0.02, 0.30, 0.45)), ground=(0.55, 0.50, 0.35), stars=False, extra="bubbles"),
    "body":            dict(sky=((0.25, 0.01, 0.04), (0.55, 0.08, 0.12)), ground=None, stars=False, extra="cells"),
}
DARK = {"space", "void", "moon", "mission_control", "underwater", "body", "city"}

INK = (0.010, 0.010, 0.015)
WHITE = (0.98, 0.98, 0.96)
ACCENT = (1.0, 0.70, 0.0)
OTHER_INK = [(0.10, 0.07, 0.18), (0.05, 0.12, 0.18)]

PROP_COLORS = {
    "heart": (0.85, 0.05, 0.10), "brain": (0.95, 0.55, 0.65), "fire": (1.0, 0.35, 0.02), "water": (0.10, 0.45, 0.95),
    "snowflake": (0.70, 0.90, 1.0), "coins": (1.0, 0.75, 0.10), "virus": (0.40, 0.85, 0.30), "dna": (0.35, 0.65, 1.0),
    "warning": (1.0, 0.75, 0.0), "check": (0.15, 0.80, 0.30), "cross": (0.90, 0.15, 0.15), "skull": (0.92, 0.90, 0.85),
    "shield": (0.20, 0.45, 0.90), "battery": (0.20, 0.85, 0.35), "radar": (0.15, 0.85, 0.45), "eye": (0.95, 0.95, 0.95),
    "thermometer": (0.95, 0.20, 0.15), "question": (1.0, 0.80, 0.10), "explosion": (1.0, 0.50, 0.05),
    "lightning": (1.0, 0.90, 0.10), "clock": (0.95, 0.95, 0.92), "phone": (0.10, 0.10, 0.12), "bed": (0.40, 0.45, 0.80),
    "flag_india": (1.0, 0.55, 0.10), "arrow_up": (0.15, 0.85, 0.35), "arrow_down": (0.95, 0.20, 0.15),
    "tank": (0.30, 0.38, 0.22), "submarine": (0.20, 0.22, 0.25), "ship": (0.45, 0.48, 0.52),
    "helicopter": (0.30, 0.36, 0.28), "jet": (0.55, 0.58, 0.62), "missile": (0.85, 0.85, 0.82),
}
LABELS = {"question": "?", "warning": "!", "check": "✓", "cross": "✗", "arrow_up": "▲", "arrow_down": "▼",
          "coins": "₹", "skull": "☠"}


# ------------------------------------------------------------------ small helpers

def _args() -> dict:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    if not argv:
        raise SystemExit("usage: blender -b -P blender_scene.py -- spec.json")
    return json.loads(Path(argv[0]).read_text(encoding="utf-8"))


def _socket(node, *names):
    for n in names:
        if n in node.inputs:
            return node.inputs[n]
    return None


def material(name: str, color, *, rough: float = 0.5, metal: float = 0.0, emit: float = 0.0, spec: float = 0.5):
    m = bpy.data.materials.new(name)
    m.diffuse_color = (*color, 1.0)  # what Workbench shows
    if bpy.app.version < (5, 0, 0):  # always on (and deprecated) from Blender 5
        m.use_nodes = True
    bsdf = m.node_tree.nodes.get("Principled BSDF") if m.node_tree else None
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (*color, 1.0)
        bsdf.inputs["Roughness"].default_value = rough
        bsdf.inputs["Metallic"].default_value = metal
        s = _socket(bsdf, "Specular IOR Level", "Specular")
        if s:
            s.default_value = spec
        if emit:
            e = _socket(bsdf, "Emission Color", "Emission")
            if e:
                e.default_value = (*color, 1.0)
            es = _socket(bsdf, "Emission Strength")
            if es:
                es.default_value = emit
    return m


def link(obj, parent=None):
    bpy.context.scene.collection.objects.link(obj)
    if parent is not None:
        obj.parent = parent
    return obj


def mesh_obj(name: str, kind: str, mat=None, parent=None, loc=(0, 0, 0), scale=(1, 1, 1), rot=(0, 0, 0), **kw):
    """A primitive made with bmesh (no operators: works the same in background mode and the bpy module)."""
    import bmesh

    bm = bmesh.new()
    if kind == "sphere":
        bmesh.ops.create_uvsphere(bm, u_segments=kw.get("seg", 32), v_segments=kw.get("rings", 16), radius=1.0)
    elif kind == "ico":
        bmesh.ops.create_icosphere(bm, subdivisions=kw.get("sub", 2), radius=1.0)
    elif kind == "cylinder":
        bmesh.ops.create_cone(bm, cap_ends=True, segments=kw.get("seg", 32), radius1=1.0, radius2=1.0, depth=2.0)
    elif kind == "cone":
        bmesh.ops.create_cone(bm, cap_ends=True, segments=kw.get("seg", 32), radius1=1.0, radius2=kw.get("tip", 0.0),
                              depth=2.0)
    elif kind == "cube":
        bmesh.ops.create_cube(bm, size=2.0)
    elif kind == "torus":
        r, t = kw.get("major", 1.0), kw.get("minor", 0.08)
        verts = []
        for i in range(48):
            a = 2 * math.pi * i / 48
            ring = []
            for j in range(12):
                b = 2 * math.pi * j / 12
                ring.append(bm.verts.new(((r + t * math.cos(b)) * math.cos(a), (r + t * math.cos(b)) * math.sin(a),
                                          t * math.sin(b))))
            verts.append(ring)
        for i in range(48):
            for j in range(12):
                bm.faces.new((verts[i][j], verts[(i + 1) % 48][j], verts[(i + 1) % 48][(j + 1) % 12],
                              verts[i][(j + 1) % 12]))
    elif kind == "plane":
        bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=1.0)
    else:
        raise ValueError(kind)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    if kind in ("sphere", "ico", "cylinder", "cone", "torus"):
        for p in me.polygons:
            p.use_smooth = True
    ob = bpy.data.objects.new(name, me)
    if mat:
        ob.data.materials.append(mat)
    ob.location, ob.scale, ob.rotation_euler = loc, scale, rot
    return link(ob, parent)


def empty(name: str, parent=None, loc=(0, 0, 0)):
    ob = bpy.data.objects.new(name, None)
    ob.location = loc
    return link(ob, parent)


def poly_obj(name: str, pts: list[tuple[float, float]], depth: float, mat, parent=None, loc=(0, 0, 0)):
    """A flat outline (x, z points, facing the camera) extruded `depth` deep: stars, bolts, warning signs."""
    import bmesh

    bm = bmesh.new()
    front = [bm.verts.new((x, -depth / 2, z)) for x, z in pts]
    face = bm.faces.new(front)
    ext = bmesh.ops.extrude_face_region(bm, geom=[face])
    moved = [g for g in ext["geom"] if isinstance(g, bmesh.types.BMVert)]
    bmesh.ops.translate(bm, vec=(0, depth, 0), verts=moved)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    ob.data.materials.append(mat)
    ob.location = loc
    return link(ob, parent)


def star_points(n: int = 5, outer: float = 0.48, inner: float = 0.2) -> list[tuple[float, float]]:
    return [((outer if i % 2 == 0 else inner) * math.sin(math.pi * i / n),
             (outer if i % 2 == 0 else inner) * math.cos(math.pi * i / n)) for i in range(2 * n)]


def text_obj(name: str, body: str, mat, font, size: float, extrude: float = 0.06, parent=None, loc=(0, 0, 0)):
    cu = bpy.data.curves.new(name, type="FONT")
    cu.body = body
    cu.size = size
    cu.extrude = extrude
    cu.bevel_depth = extrude * 0.1
    cu.align_x, cu.align_y = "CENTER", "CENTER"
    if font:
        cu.font = font
    ob = bpy.data.objects.new(name, cu)
    ob.data.materials.append(mat)
    ob.location = loc
    ob.rotation_euler = (math.pi / 2, 0, 0)  # stand it up, facing the camera (-Y)
    return link(ob, parent)


def key(ob, path: str, frame: int, value=None, index: int = -1):
    if value is not None:
        if index >= 0:
            getattr(ob, path)[index] = value
        else:
            setattr(ob, path, value)
    ob.keyframe_insert(data_path=path, frame=frame, index=index)


def ease_out_back(x: float) -> float:
    x = max(0.0, min(1.0, x))
    c1, c3 = 1.70158, 2.70158
    return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2


# ------------------------------------------------------------------ the figure

class Figure:
    """A glossy black figure with big white eyes. Pivots (empties) at the shoulders, hips and neck are what the
    actions animate."""

    def __init__(self, name: str, body_color, height: float = 2.0, loc=(0.0, 0.0, 0.0)):
        s = height / 2.0
        self.s = s
        ink = material(name + "_ink", body_color, rough=0.32, spec=0.6)
        white = material(name + "_eye", WHITE, rough=0.25, emit=0.15)
        black = material(name + "_pupil", (0.0, 0.0, 0.0), rough=0.2)
        self.root = empty(name, loc=loc)
        self.hips = empty(name + "_hips", self.root, (0, 0, 0.78 * s))
        self.torso = mesh_obj(name + "_torso", "sphere", ink, self.hips, (0, 0, 0.30 * s), (0.30 * s, 0.22 * s, 0.42 * s))
        self.neck = empty(name + "_neck", self.hips, (0, 0, 0.70 * s))
        self.head = mesh_obj(name + "_head", "sphere", ink, self.neck, (0, 0, 0.28 * s), (0.30 * s,) * 3)
        self.eyes = []
        for side in (-1, 1):
            eye = mesh_obj(name + f"_eye{side}", "sphere", white, self.neck, (side * 0.12 * s, -0.24 * s, 0.32 * s),
                           (0.085 * s, 0.05 * s, 0.12 * s))
            mesh_obj(name + f"_pupil{side}", "sphere", black, eye, (0.0, -0.75, -0.05), (0.45, 0.4, 0.45))
            self.eyes.append(eye)
        self.arms, self.legs = [], []
        for side in (-1, 1):
            sh = empty(name + f"_shoulder{side}", self.hips, (side * 0.30 * s, 0, 0.55 * s))
            mesh_obj(name + f"_arm{side}", "cylinder", ink, sh, (0, 0, -0.30 * s), (0.065 * s, 0.065 * s, 0.30 * s), seg=16)
            mesh_obj(name + f"_hand{side}", "sphere", ink, sh, (0, 0, -0.62 * s), (0.085 * s,) * 3, seg=16, rings=8)
            hip = empty(name + f"_hip{side}", self.hips, (side * 0.13 * s, 0, 0.02 * s))
            mesh_obj(name + f"_leg{side}", "cylinder", ink, hip, (0, 0, -0.36 * s), (0.08 * s, 0.08 * s, 0.38 * s), seg=16)
            mesh_obj(name + f"_foot{side}", "sphere", ink, hip, (0, -0.05 * s, -0.76 * s), (0.10 * s, 0.15 * s, 0.06 * s),
                     seg=16, rings=8)
            self.arms.append(sh)
            self.legs.append(hip)
        # rest pose: arms a little out from the body
        for side, sh in zip((-1, 1), self.arms):
            sh.rotation_euler = (0, -side * 0.15, 0)

    def mood(self, mood: str) -> None:
        sx, sz, tilt = 1.0, 1.0, 0.0
        if mood == "surprised" or mood == "scared":
            sx, sz = 1.25, 1.3
        elif mood == "sleepy":
            sz = 0.35
        elif mood == "happy":
            sz = 0.8
        elif mood in ("sad", "angry"):
            tilt = 0.35 if mood == "angry" else -0.35
        for side, eye in zip((-1, 1), self.eyes):
            eye.scale = (eye.scale[0] * sx, eye.scale[1], eye.scale[2] * sz)
            eye.rotation_euler = (0, side * tilt, 0)

    def animate(self, action: str, frames: int, fps: int, x0: float, x1: float, phase: float = 0.0) -> None:
        """Keyframes for the whole scene, every 2 frames (smooth enough, and quick to build)."""
        step = 2
        for f in list(range(1, frames + 1, step)) + [frames]:
            t = (f - 1) / fps + phase
            u = (f - 1) / max(1, frames - 1)
            x, z, lean, head_pitch, head_turn = x0 + (x1 - x0) * u, 0.0, 0.0, 0.0, 0.0
            arm = [(0.0, -0.15), (0.0, 0.15)]  # (forward swing, out) per side
            leg = [0.0, 0.0]
            breathe = 1.0 + 0.015 * math.sin(t * 2.4)
            if action in ("walk", "run"):
                spd = 9.0 if action == "run" else 6.0
                amp = 0.75 if action == "run" else 0.45
                sw = math.sin(t * spd)
                leg = [sw * amp, -sw * amp]
                arm = [(-sw * amp * 0.9, -0.12), (sw * amp * 0.9, 0.12)]
                z = abs(math.cos(t * spd)) * (0.10 if action == "run" else 0.05) * self.s
                lean = 0.18 if action == "run" else 0.06
            elif action == "point":
                arm = [(0.0, -0.15), (-0.35, 2.0 + 0.06 * math.sin(t * 3.0))]  # up and out, at the icons
                head_turn, head_pitch = -0.2, 0.2
            elif action == "shock":
                jump = max(0.0, math.sin(min(1.0, t / 0.45) * math.pi))
                z = jump * 0.35 * self.s
                arm = [(0.0, -1.1 - 0.2 * jump), (0.0, 1.1 + 0.2 * jump)]
                leg = [0.15 * jump, -0.15 * jump]
            elif action == "cheer":
                b = abs(math.sin(t * 5.0))
                z = b * 0.12 * self.s
                arm = [(0.0, -2.6 - 0.15 * b), (0.0, 2.6 + 0.15 * b)]
            elif action == "think":
                arm = [(0.0, -0.15), (-2.2, 0.55)]
                head_pitch, head_turn = -0.12, 0.2 * math.sin(t * 0.8)
            elif action == "look_up":
                head_pitch = 0.55
                arm = [(0.0, -0.35), (0.0, 0.35)]
            elif action == "float":
                z = (0.35 + 0.12 * math.sin(t * 1.6)) * self.s
                arm = [(0.3 * math.sin(t * 1.3), -0.9), (-0.3 * math.sin(t * 1.3), 0.9)]
                leg = [0.25 * math.sin(t * 1.1), -0.25 * math.sin(t * 1.1)]
                lean = 0.1 * math.sin(t * 0.9)
            else:  # stand
                head_turn = 0.12 * math.sin(t * 0.7)
                arm = [(0.05 * math.sin(t * 1.7), -0.15), (-0.05 * math.sin(t * 1.7), 0.15)]
            key(self.root, "location", f, (x, self.root.location[1], z))
            key(self.hips, "rotation_euler", f, (lean, 0.0, 0.0))
            key(self.torso, "scale", f, (self.torso.scale[0], self.torso.scale[1], 0.42 * self.s * breathe))
            key(self.neck, "rotation_euler", f, (head_pitch, 0.0, head_turn))
            for (swing, out), sh in zip(arm, self.arms):
                key(sh, "rotation_euler", f, (swing, -out, 0.0))  # out > 0: away from the body
            for a, hip in zip(leg, self.legs):
                key(hip, "rotation_euler", f, (a, 0.0, 0.0))
        # blinks: the eyes squash shut for 3 frames every few seconds
        rng = random.Random(hash(self.root.name) & 0xFFFF)
        f = rng.randint(20, 60)
        while f < frames - 4:
            for eye in self.eyes:
                full = eye.scale[2]
                key(eye, "scale", f - 1, None, 2)
                key(eye, "scale", f + 1, full * 0.1, 2)
                key(eye, "scale", f + 3, full, 2)
            f += rng.randint(70, 130)


# ------------------------------------------------------------------ props (the icons, in 3D)

def build_prop(name: str, font, parent) -> None:
    """A recognisable 3D model of a prop, about 1 unit across, centred on `parent`."""
    c = PROP_COLORS.get(name)
    M = lambda col, **kw: material(f"{name}_{len(bpy.data.materials)}", col, **kw)  # noqa: E731
    if name == "rocket":
        body = M((0.95, 0.95, 0.95), rough=0.3)
        mesh_obj("r_body", "cylinder", body, parent, (0, 0, 0), (0.16, 0.16, 0.42))
        mesh_obj("r_nose", "cone", M((0.9, 0.15, 0.1)), parent, (0, 0, 0.62), (0.16, 0.16, 0.2))
        for k in range(3):
            a = 2 * math.pi * k / 3
            mesh_obj("r_fin", "cube", M((0.9, 0.15, 0.1)), parent, (0.2 * math.cos(a), 0.2 * math.sin(a), -0.32),
                     (0.10, 0.015, 0.12), (0, 0, a))
        mesh_obj("r_flame", "cone", M((1.0, 0.55, 0.05), emit=6.0), parent, (0, 0, -0.62), (0.12, 0.12, 0.2),
                 (math.pi, 0, 0))
    elif name in ("planet", "earth", "moon", "sun"):
        col = {"planet": (0.85, 0.55, 0.30), "earth": (0.10, 0.35, 0.85), "moon": (0.70, 0.70, 0.70),
               "sun": (1.0, 0.65, 0.10)}[name]
        mesh_obj(name, "sphere", M(col, rough=0.7, emit=8.0 if name == "sun" else 0.0), parent, scale=(0.45,) * 3)
        if name == "planet":
            mesh_obj("ring", "torus", M((0.95, 0.85, 0.6)), parent, rot=(1.2, 0.2, 0), scale=(0.75, 0.75, 0.75),
                     major=1.0, minor=0.05)
        elif name == "earth":
            land = M((0.15, 0.6, 0.2), rough=0.8)
            rng = random.Random(7)
            for _ in range(7):
                th, ph = rng.uniform(0, 2 * math.pi), rng.uniform(-1.0, 1.0)
                p = (0.43 * math.cos(ph) * math.cos(th), 0.43 * math.cos(ph) * math.sin(th), 0.43 * math.sin(ph))
                mesh_obj("land", "sphere", land, parent, p, (0.14, 0.14, 0.05), (ph, 0, th), seg=12, rings=6)
        elif name == "moon":
            dark = M((0.45, 0.45, 0.47), rough=0.9)
            for p in ((0.2, -0.35, 0.15), (-0.18, -0.38, -0.1), (0.05, -0.42, -0.25)):
                mesh_obj("crater", "sphere", dark, parent, p, (0.09, 0.03, 0.09), seg=12, rings=6)
    elif name == "satellite":
        mesh_obj("s_body", "cube", M((0.85, 0.7, 0.2), metal=0.8, rough=0.3), parent, scale=(0.16, 0.16, 0.2))
        for side in (-1, 1):
            mesh_obj("s_panel", "cube", M((0.1, 0.2, 0.55), metal=0.5, rough=0.25), parent, (side * 0.5, 0, 0),
                     (0.3, 0.01, 0.14))
        mesh_obj("s_dish", "cone", M((0.9, 0.9, 0.9)), parent, (0, 0, 0.3), (0.12, 0.12, 0.06), (math.pi, 0, 0), tip=0.9)
    elif name == "atom":
        mesh_obj("nucleus", "sphere", M((0.95, 0.3, 0.2), emit=1.0), parent, scale=(0.13,) * 3)
        for k in range(3):
            mesh_obj("orbit", "torus", M((0.35, 0.75, 1.0), emit=3.0), parent, rot=(1.2, 0, k * math.pi / 3),
                     scale=(0.45,) * 3, major=1.0, minor=0.03)
    elif name in ("jet", "missile"):
        col = PROP_COLORS[name]
        root = empty(name + "_rot", parent)
        root.rotation_euler = (0, math.radians(-60), 0)  # nose up and to the right
        mesh_obj("f_body", "cylinder", M(col, metal=0.4, rough=0.35), root, (0, 0, 0), (0.09, 0.09, 0.45))
        mesh_obj("f_nose", "cone", M(col, metal=0.4, rough=0.35), root, (0, 0, 0.6), (0.09, 0.09, 0.15))
        if name == "jet":
            mesh_obj("f_wing", "cube", M(col, metal=0.4), root, (0, 0, -0.02), (0.45, 0.02, 0.12))
            mesh_obj("f_tail", "cube", M(col, metal=0.4), root, (0, 0.08, -0.38), (0.02, 0.12, 0.08))
        else:
            for k in range(4):
                mesh_obj("f_fin", "cube", M((0.8, 0.1, 0.1)), root, (0, 0, -0.38), (0.15, 0.01, 0.06),
                         (0, 0, k * math.pi / 2))
        mesh_obj("f_flame", "cone", M((1.0, 0.55, 0.05), emit=6.0), root, (0, 0, -0.6), (0.07, 0.07, 0.15),
                 (math.pi, 0, 0))
    elif name in ("ship", "submarine", "tank", "helicopter"):
        col = PROP_COLORS[name]
        mat = M(col, rough=0.55, metal=0.3)
        if name == "submarine":
            mesh_obj("hull", "sphere", mat, parent, scale=(0.5, 0.14, 0.14))
            mesh_obj("sail", "cube", mat, parent, (0.05, 0, 0.17), (0.09, 0.03, 0.08))
        elif name == "ship":
            mesh_obj("hull", "cube", mat, parent, (0, 0, -0.1), (0.5, 0.12, 0.08))
            mesh_obj("bridge", "cube", M((0.85, 0.85, 0.85)), parent, (-0.05, 0, 0.06), (0.12, 0.08, 0.1))
            mesh_obj("mast", "cylinder", mat, parent, (-0.05, 0, 0.25), (0.015, 0.015, 0.12))
        elif name == "tank":
            mesh_obj("hull", "cube", mat, parent, (0, 0, -0.1), (0.4, 0.2, 0.09))
            mesh_obj("turret", "sphere", mat, parent, (0, 0, 0.02), (0.18, 0.15, 0.08))
            mesh_obj("gun", "cylinder", mat, parent, (0.32, 0, 0.04), (0.02, 0.02, 0.22), (0, math.pi / 2, 0))
        else:
            mesh_obj("cabin", "sphere", mat, parent, scale=(0.3, 0.17, 0.18))
            mesh_obj("tailboom", "cylinder", mat, parent, (-0.42, 0, 0.03), (0.03, 0.03, 0.25), (0, math.pi / 2, 0))
            mesh_obj("rotor", "cube", M((0.1, 0.1, 0.1)), parent, (0, 0, 0.24), (0.6, 0.03, 0.01))
    elif name == "star":
        poly_obj("star", star_points(), 0.14, M((1.0, 0.82, 0.15), emit=2.0, rough=0.3), parent)
    elif name == "heart":
        red = M(PROP_COLORS["heart"], rough=0.3, spec=0.8)
        for side in (-1, 1):
            mesh_obj("lobe", "sphere", red, parent, (side * 0.16, 0, 0.12), (0.23, 0.17, 0.23))
        mesh_obj("tip", "cone", red, parent, (0, 0, -0.16), (0.33, 0.15, 0.3), (math.pi, 0, 0))
    elif name == "water":
        blue = M(PROP_COLORS["water"], rough=0.05, spec=1.0)
        mesh_obj("drop", "sphere", blue, parent, (0, 0, -0.1), (0.3, 0.3, 0.3))
        mesh_obj("drop_tip", "cone", blue, parent, (0, 0, 0.2), (0.27, 0.27, 0.27), seg=32)
    elif name == "eye":
        mesh_obj("eyeball", "sphere", M((0.97, 0.97, 0.95), rough=0.2), parent, scale=(0.45, 0.2, 0.28))
        mesh_obj("iris", "sphere", M((0.15, 0.45, 0.85), rough=0.2), parent, (0, -0.15, 0), (0.15, 0.06, 0.15))
        mesh_obj("pupil", "sphere", M((0.0, 0.0, 0.0)), parent, (0, -0.19, 0), (0.07, 0.04, 0.07))
    elif name == "clock":
        mesh_obj("face", "cylinder", M((0.97, 0.97, 0.93), rough=0.4), parent, scale=(0.42, 0.42, 0.05),
                 rot=(math.pi / 2, 0, 0), seg=48)
        mesh_obj("rim", "torus", M((0.15, 0.15, 0.18), metal=0.6), parent, rot=(math.pi / 2, 0, 0),
                 scale=(0.42,) * 3, major=1.0, minor=0.08)
        hand = M((0.05, 0.05, 0.06))
        mesh_obj("hour", "cube", hand, parent, (0.06, -0.07, 0.06), (0.02, 0.01, 0.12), (0, -0.8, 0))
        mesh_obj("minute", "cube", hand, parent, (0, -0.07, 0.15), (0.015, 0.01, 0.17))
    elif name == "brain":
        pink = M(PROP_COLORS["brain"], rough=0.45)
        for x, z, r in ((-0.18, 0.08, 0.2), (0.0, 0.14, 0.22), (0.18, 0.08, 0.2), (-0.22, -0.1, 0.16),
                        (0.22, -0.1, 0.16), (-0.06, -0.08, 0.2), (0.08, -0.06, 0.2)):
            mesh_obj("lobe", "sphere", pink, parent, (x, 0, z), (r, r * 0.8, r), seg=20, rings=10)
    elif name == "dna":
        a_mat, b_mat, rung = M((0.35, 0.65, 1.0), emit=0.5), M((1.0, 0.4, 0.6), emit=0.5), M((0.9, 0.9, 0.9))
        for i in range(12):
            z = -0.5 + i / 11
            ang = i * 0.6
            p1 = (0.18 * math.cos(ang), 0.18 * math.sin(ang), z)
            p2 = (-p1[0], -p1[1], z)
            mesh_obj("na", "sphere", a_mat, parent, p1, (0.055,) * 3, seg=12, rings=6)
            mesh_obj("nb", "sphere", b_mat, parent, p2, (0.055,) * 3, seg=12, rings=6)
            mesh_obj("rung", "cylinder", rung, parent, (0, 0, z), (0.015, 0.015, 0.18), (0, math.pi / 2, ang), seg=8)
    elif name == "lightning":
        bolt = [(0.08, 0.5), (-0.22, -0.02), (-0.02, -0.02), (-0.12, -0.5), (0.24, 0.08), (0.04, 0.08)]
        poly_obj("bolt", bolt, 0.12, M(PROP_COLORS["lightning"], emit=3.0), parent)
    elif name == "warning":
        poly_obj("sign", [(0, 0.45), (0.5, -0.38), (-0.5, -0.38)], 0.08, M(PROP_COLORS["warning"], rough=0.3), parent)
        text_obj("mark", "!", M((0.02, 0.02, 0.03)), font, 0.5, 0.02, parent, (0, -0.06, -0.04))
    elif name == "fire":
        for k, (col, sc) in enumerate((((1.0, 0.25, 0.02), 0.32), ((1.0, 0.55, 0.05), 0.22), ((1.0, 0.9, 0.3), 0.12))):
            mesh_obj("flame", "cone", M(col, emit=4.0 + k * 2), parent, (0, -0.05 * k, -0.1 + 0.04 * k),
                     (sc, sc, sc * 1.6), seg=24)
    elif name == "explosion":
        poly_obj("burst", star_points(9, 0.5, 0.28), 0.12, M((1.0, 0.45, 0.05), emit=3.0), parent)
        poly_obj("core", star_points(7, 0.3, 0.17), 0.14, M((1.0, 0.9, 0.3), emit=4.0), parent, (0, -0.04, 0))
    elif name == "black_hole":
        tilt = (1.25, 0.0, 0.25)
        mesh_obj("shadow", "sphere", M((0.0, 0.0, 0.0), rough=1.0, spec=0.0), parent, scale=(0.24,) * 3)
        for k, (col, rad, w) in enumerate((((1.0, 0.35, 0.05), 0.62, 0.11), ((1.0, 0.6, 0.15), 0.46, 0.07),
                                           ((1.0, 0.85, 0.5), 0.32, 0.04))):
            mesh_obj("disk", "torus", M(col, emit=1.2 - 0.3 * k, rough=0.4), parent, rot=tilt, scale=(1, 1, 0.25),
                     major=rad, minor=w)
        mesh_obj("ring", "torus", M((1.0, 0.55, 0.15), emit=1.5), parent, rot=(math.pi / 2, 0, 0),
                 major=0.27, minor=0.025)  # the photon ring seen face-on, bent around the shadow
    elif name == "galaxy":
        mesh_obj("core", "sphere", M((1.0, 0.9, 0.7), emit=2.0), parent, scale=(0.12, 0.12, 0.12))
        rng = random.Random(3)
        star = M((0.7, 0.6, 1.0), emit=1.5)
        warm = M((1.0, 0.8, 0.5), emit=1.5)
        holder = empty("galaxy_disc", parent)
        holder.rotation_euler = (math.radians(65), 0, 0)  # mostly face-on, a little tilted back
        for arm in range(3):
            for k in range(22):
                t = k / 22
                a_ = arm * 2 * math.pi / 3 + t * 3.0
                rr = 0.1 + t * 0.5
                p = (rr * math.cos(a_) + rng.uniform(-0.02, 0.02), rr * math.sin(a_) + rng.uniform(-0.02, 0.02), 0)
                mesh_obj("gstar", "ico", warm if t < 0.35 else star, holder, p, (0.055 - t * 0.03,) * 3, sub=1)
        mesh_obj("glow", "sphere", M((0.16, 0.08, 0.38), emit=0.5), holder, (0, 0, -0.05), (0.66, 0.66, 0.01))
    elif name == "space_station":
        hull = M((0.85, 0.85, 0.88), metal=0.3, rough=0.4)
        panel = M((0.12, 0.2, 0.55), metal=0.5, rough=0.25)
        mesh_obj("truss", "cube", hull, parent, scale=(0.62, 0.03, 0.03))
        mesh_obj("module", "cylinder", hull, parent, rot=(math.pi / 2, 0, 0), scale=(0.09, 0.09, 0.3))
        mesh_obj("module2", "cylinder", hull, parent, (0, 0, -0.12), (0.07, 0.07, 0.15), (0, math.pi / 2, 0))
        for x in (-0.52, -0.36, 0.36, 0.52):
            for z in (-1, 1):
                mesh_obj("array", "cube", panel, parent, (x, 0, z * 0.24), (0.06, 0.005, 0.2))
    elif name == "telescope":
        gold = M((1.0, 0.7, 0.15), metal=0.35, rough=0.3, emit=0.25)  # full metal mirrors nothing in space: black
        holder = empty("mirror", parent, (0, 0, 0.1))
        holder.rotation_euler = (-0.35, 0, 0)
        for gx, gz in ((0, 0), (-0.21, 0.12), (0.21, 0.12), (-0.21, -0.12), (0.21, -0.12), (0, 0.24), (0, -0.24)):
            poly_obj("seg", [(gx + 0.115 * math.cos(math.pi / 3 * k), gz + 0.115 * math.sin(math.pi / 3 * k))
                             for k in range(6)], 0.03, gold, holder)
        mesh_obj("shield", "cube", M((0.75, 0.5, 0.8), metal=0.6, rough=0.3), parent, (0, 0.1, -0.35),
                 (0.55, 0.3, 0.015), (0.15, 0, 0))
        mesh_obj("strut", "cylinder", M((0.3, 0.3, 0.33)), parent, (0, 0, -0.18), (0.02, 0.02, 0.18))
    elif name == "astronaut":
        suit = M((0.95, 0.95, 0.96), rough=0.6)
        mesh_obj("body", "sphere", suit, parent, (0, 0, -0.12), (0.22, 0.17, 0.28))
        mesh_obj("helmet", "sphere", suit, parent, (0, 0, 0.27), (0.2,) * 3)
        mesh_obj("visor", "sphere", M((0.9, 0.65, 0.2), metal=1.0, rough=0.1), parent, (0, -0.08, 0.27),
                 (0.15, 0.13, 0.13))
        mesh_obj("pack", "cube", suit, parent, (0, 0.17, -0.08), (0.18, 0.07, 0.22))
        for side in (-1, 1):
            mesh_obj("arm", "cylinder", suit, parent, (side * 0.27, 0, -0.08), (0.07, 0.07, 0.17), (0, side * 0.5, 0))
            mesh_obj("leg", "cylinder", suit, parent, (side * 0.1, 0, -0.48), (0.08, 0.08, 0.16))
        mesh_obj("flag", "cube", M((1.0, 0.55, 0.1)), parent, (0.1, -0.17, 0.0), (0.05, 0.005, 0.03))
    elif name == "rover":
        body = M((0.88, 0.88, 0.9), metal=0.4, rough=0.35)
        wheel = M((0.12, 0.12, 0.13), rough=0.8)
        mesh_obj("deck", "cube", body, parent, (0, 0, 0.0), (0.42, 0.25, 0.08))
        mesh_obj("mast", "cylinder", body, parent, (0.25, -0.1, 0.25), (0.02, 0.02, 0.2))
        mesh_obj("head", "cube", body, parent, (0.25, -0.1, 0.47), (0.07, 0.05, 0.04))
        mesh_obj("eye", "sphere", M((0.05, 0.05, 0.06), rough=0.1), parent, (0.25, -0.155, 0.47), (0.025,) * 3)
        for x in (-0.32, 0.0, 0.32):
            for y in (-0.28, 0.28):
                mesh_obj("wheel", "cylinder", wheel, parent, (x, y, -0.2), (0.11, 0.11, 0.05), (math.pi / 2, 0, 0))
    elif name == "comet":
        mesh_obj("nucleus", "ico", M((0.9, 0.95, 1.0), emit=3.0), parent, (0.3, 0, 0.3), (0.13,) * 3, sub=2)
        mesh_obj("coma", "sphere", M((0.6, 0.85, 1.0), emit=2.0), parent, (0.3, 0.01, 0.3), (0.2,) * 3)
        mesh_obj("tail", "cone", M((0.45, 0.75, 1.0), emit=2.5), parent, (-0.1, 0.02, -0.1), (0.16, 0.02, 0.55),
                 (0, math.radians(-135), 0))
    elif name == "asteroid":
        import bmesh

        rng = random.Random(9)
        ob = mesh_obj("rock", "ico", M((0.45, 0.4, 0.36), rough=0.95), parent, scale=(0.42, 0.34, 0.32), sub=3)
        bm = bmesh.new()
        bm.from_mesh(ob.data)
        for v in bm.verts:  # lumpy, like a real asteroid
            v.co *= rng.uniform(0.82, 1.12)
        bm.to_mesh(ob.data)
        bm.free()
    elif name == "mars":
        mesh_obj("mars", "sphere", M((0.78, 0.32, 0.15), rough=0.85), parent, scale=(0.45,) * 3, seg=48, rings=24)
        dark = M((0.55, 0.2, 0.1), rough=0.9)
        for p in ((0.15, -0.4, 0.1), (-0.2, -0.38, -0.12), (0.05, -0.42, -0.2)):
            mesh_obj("maria", "sphere", dark, parent, (p[0], -0.425, p[2]), (0.13, 0.02, 0.06), seg=12, rings=6)
        mesh_obj("cap", "sphere", M((0.97, 0.96, 0.95), rough=0.5), parent, (0, 0, 0.42), (0.16, 0.16, 0.05))
    else:  # everything else: a glossy coin-like badge with its symbol or word, in its own colour
        col = c or (0.95, 0.75, 0.15)
        mesh_obj("badge", "cylinder", M(col, rough=0.3, metal=0.2), parent, scale=(0.45, 0.45, 0.06),
                 rot=(math.pi / 2, 0, 0), seg=48)
        label = LABELS.get(name) or name.replace("_", " ").upper()[:10]
        txt_col = (0.02, 0.02, 0.03) if sum(col) > 1.6 else WHITE
        size = 0.5 if len(label) <= 2 else max(0.15, 1.0 / len(label))
        text_obj("badge_text", label, material("badge_txt", txt_col, emit=0.3), font, size, 0.02, parent,
                 (0, -0.07, 0))


# ------------------------------------------------------------------ the set

def build_set(setting: str, rng: random.Random, vertical: bool, bare: bool = False) -> dict:
    """The sky, ground, stars and scenery of a setting. bare: the sky only (explainer scenes)."""
    spec = SETS.get(setting) or SETS["void"]
    scene = bpy.context.scene
    world = bpy.data.worlds.new("sky")
    scene.world = world
    top, horizon = spec["sky"]
    world.color = horizon
    if bpy.app.version < (5, 0, 0):
        world.use_nodes = True
    nt = world.node_tree
    if nt:
        nodes, links = nt.nodes, nt.links
        bg = nodes.get("Background") or nodes.new("ShaderNodeBackground")
        out = nodes.get("World Output") or nodes.new("ShaderNodeOutputWorld")
        tc = nodes.new("ShaderNodeTexCoord")
        sep = nodes.new("ShaderNodeSeparateXYZ")
        ramp = nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position, ramp.color_ramp.elements[0].color = 0.0, (*horizon, 1.0)
        ramp.color_ramp.elements[1].position, ramp.color_ramp.elements[1].color = 0.45, (*top, 1.0)
        links.new(tc.outputs["Generated"], sep.inputs[0])
        links.new(sep.outputs["Z"], ramp.inputs["Fac"])
        links.new(ramp.outputs["Color"], bg.inputs["Color"])
        bg.inputs["Strength"].default_value = 1.0
        links.new(bg.outputs["Background"], out.inputs["Surface"])

    if bare:
        return spec
    ground_z = 0.0
    if spec["ground"] is not None:
        mesh_obj("ground", "plane", material("ground", spec["ground"], rough=0.85), scale=(60, 60, 1),
                 loc=(0, 20, ground_z))
    if spec["stars"]:
        star = material("starlight", (1, 1, 1), emit=12.0)
        for _ in range(140):
            a, e = rng.uniform(-1.3, 1.3), rng.uniform(0.05, 1.2)
            d = rng.uniform(55, 70)
            mesh_obj("star", "ico", star, loc=(d * math.sin(a), d * math.cos(a), d * math.sin(e) + 2),
                     scale=(rng.choice([0.05, 0.07, 0.1, 0.14]),) * 3, sub=1)
    extra = spec["extra"]
    far = 18.0
    if extra == "earth":
        mesh_obj("earth_bg", "sphere", material("earth_bg", (0.08, 0.30, 0.80), rough=0.6, emit=0.4),
                 loc=(7, far + 12, -8), scale=(9, 9, 9), seg=64, rings=32)
    elif extra == "moon":
        dark = material("crater", (0.22, 0.22, 0.23), rough=0.95)
        for _ in range(14):
            mesh_obj("crater", "sphere", dark, loc=(rng.uniform(-8, 8), rng.uniform(2, 25), -0.02),
                     scale=(rng.uniform(0.4, 1.6),) * 2 + (0.05,), seg=24, rings=8)
        mesh_obj("earth_sky", "sphere", material("earth_sky", (0.1, 0.35, 0.85), emit=2.0),
                 loc=(-5, 45, 16), scale=(2.2,) * 3)
    elif extra == "tower":
        steel = material("tower", (0.55, 0.12, 0.08), metal=0.6, rough=0.4)
        mesh_obj("tower", "cube", steel, loc=(3.2, 9, 5), scale=(0.6, 0.6, 5))
        mesh_obj("bigrocket", "cylinder", material("bigrocket", (0.95, 0.95, 0.95)), loc=(1.6, 9, 5),
                 scale=(0.8, 0.8, 5))
        mesh_obj("bignose", "cone", material("bignose", (0.95, 0.95, 0.95)), loc=(1.6, 9, 11), scale=(0.8, 0.8, 1))
    elif extra == "skyline":
        lit = material("window", (1.0, 0.8, 0.45), emit=3.0)
        for i in range(26):
            x = -16 + i * 1.3 + rng.uniform(-0.2, 0.2)
            h = rng.uniform(2, 9)
            mesh_obj("bldg", "cube", material(f"bldg{i}", (0.05, 0.05, 0.08)), loc=(x, far + rng.uniform(0, 6), h),
                     scale=(0.55, 0.55, h))
            for _ in range(rng.randint(2, 6)):
                mesh_obj("win", "cube", lit, loc=(x + rng.uniform(-0.3, 0.3), far - 0.6, rng.uniform(0.5, 2 * h - 0.5)),
                         scale=(0.08, 0.02, 0.12))
    elif extra in ("interior", "board", "screens"):
        wall_col = SETS[setting]["sky"][1]
        mesh_obj("wall", "plane", material("wall", wall_col, rough=0.9), loc=(0, 6, 5), scale=(30, 1, 10),
                 rot=(math.pi / 2, 0, 0))
        if extra == "board":
            mesh_obj("board", "cube", material("board", (0.05, 0.18, 0.10), rough=0.8), loc=(0, 5.9, 2.6),
                     scale=(2.6, 0.05, 1.1))
        elif extra == "screens":
            for i, x in enumerate((-3.2, -1.1, 1.1, 3.2)):
                mesh_obj("screen", "cube", material(f"scr{i}", (0.1, 0.55, 0.9) if i % 2 else (0.1, 0.8, 0.5),
                                                    emit=2.5), loc=(x, 5.9, 2.6), scale=(0.95, 0.05, 0.6))
            mesh_obj("desk", "cube", material("desk", (0.12, 0.13, 0.16)), loc=(0, 3.5, 0.45), scale=(5, 0.6, 0.45))
        else:
            mesh_obj("desk", "cube", material("desk", (0.30, 0.22, 0.15)), loc=(2.6, 3.2, 0.4), scale=(1.1, 0.5, 0.4))
            mesh_obj("window", "cube", material("windowlight", (0.85, 0.92, 1.0), emit=2.0), loc=(-2.4, 5.9, 2.9),
                     scale=(1.1, 0.05, 0.9))
    elif extra == "trees":
        for i in range(9):
            x, y = rng.uniform(-9, 9), rng.uniform(5, 16)
            if abs(x) < 1.6 and y < 7:
                continue
            mesh_obj("trunk", "cylinder", material(f"trunk{i}", (0.25, 0.15, 0.08)), loc=(x, y, 0.8), scale=(0.15, 0.15, 0.8))
            mesh_obj("leaves", "sphere", material(f"leaf{i}", (0.10, rng.uniform(0.35, 0.55), 0.12), rough=0.8),
                     loc=(x, y, 2.1), scale=(rng.uniform(0.8, 1.3),) * 3, seg=16, rings=8)
    elif extra == "peaks":
        snow = setting == "ice"
        for i in range(8):
            h = rng.uniform(4, 10)
            mesh_obj("peak", "cone", material(f"peak{i}", (0.85, 0.9, 0.97) if snow else (0.28, 0.30, 0.36), rough=0.9),
                     loc=(-22 + i * 6 + rng.uniform(-1, 1), 30 + rng.uniform(0, 8), h * 0.5), scale=(5, 5, h * 0.5), seg=6)
    elif extra == "horizon":
        mesh_obj("sea", "plane", material("seawater", (0.02, 0.20, 0.45), rough=0.15, spec=1.0), loc=(0, 40, -0.05),
                 scale=(80, 40, 1))
        if setting == "ship_deck":
            mesh_obj("rail", "cube", material("rail", (0.6, 0.6, 0.62), metal=0.8), loc=(0, 5, 0.6), scale=(12, 0.04, 0.04))
    elif extra == "hangar":
        mesh_obj("hangar", "cylinder", material("hangar", (0.35, 0.37, 0.38), metal=0.4), loc=(-4, 16, 0),
                 scale=(4, 4, 6), rot=(0, math.pi / 2, 0))
        stripe = material("stripe", (0.95, 0.95, 0.9), emit=0.3)
        for i in range(8):
            mesh_obj("stripe", "cube", stripe, loc=(0, 2 + i * 3, 0.01), scale=(0.08, 0.7, 0.01))
    elif extra == "dunes":
        for i in range(10):
            mesh_obj("dune", "sphere", material(f"dune{i}", (0.78, 0.58, 0.32), rough=0.95),
                     loc=(rng.uniform(-18, 18), rng.uniform(10, 30), -1.5), scale=(rng.uniform(4, 8), 4, 2.2))
    elif extra == "bubbles":
        bub = material("bubble", (0.7, 0.9, 1.0), emit=1.5, rough=0.05)
        for _ in range(30):
            mesh_obj("bubble", "sphere", bub, loc=(rng.uniform(-5, 5), rng.uniform(1, 10), rng.uniform(0.3, 7)),
                     scale=(rng.uniform(0.03, 0.12),) * 3, seg=12, rings=6)
    elif extra == "cells":
        for i in range(18):
            mesh_obj("cell", "sphere", material(f"cell{i}", (0.75, 0.05, 0.08), rough=0.35, spec=0.8),
                     loc=(rng.uniform(-7, 7), rng.uniform(3, 16), rng.uniform(-3, 7)),
                     scale=(rng.uniform(0.4, 0.8),) * 2 + (0.18,), rot=(rng.uniform(0, 3), rng.uniform(0, 3), 0),
                     seg=24, rings=12)
    return spec


def build_lights(setting: str) -> None:
    dark = setting in DARK
    sun_data = bpy.data.lights.new("key", type="SUN")
    sun_data.energy = 2.2 if dark else 3.5
    sun_data.color = (1.0, 0.95, 0.88)
    sun = bpy.data.objects.new("key", sun_data)
    sun.rotation_euler = (math.radians(50), 0, math.radians(-35))
    link(sun)
    rim_data = bpy.data.lights.new("rim", type="AREA")
    rim_data.energy = 900 if dark else 400
    rim_data.size = 4
    rim_data.color = (0.55, 0.75, 1.0) if dark else (1.0, 0.95, 0.9)
    rim = bpy.data.objects.new("rim", rim_data)
    rim.location = (0, 4, 4)
    rim.rotation_euler = (math.radians(-60), 0, 0)  # from behind: the black figure gets a glowing outline
    link(rim)
    fill_data = bpy.data.lights.new("fill", type="AREA")
    fill_data.energy = 250
    fill_data.size = 6
    fill = bpy.data.objects.new("fill", fill_data)
    fill.location = (-4, -6, 3)
    fill.rotation_euler = (math.radians(70), 0, math.radians(-35))
    link(fill)


# The framing matches the 2D engine's Layout (animate.py), so captions, the hook text and YouTube's own buttons
# land in the same places: on a phone, feet at 80% of the height, icons at about a third, the callout at a fifth,
# the captions at the middle between them and the head; on a TV, "you" on the left and the icons on the right.
FRAME = {
    True: dict(lens=28, dist=7.0, cx=0.0, cz=2.7, props=[[(0.0, 4.1)], [(-1.05, 4.0), (1.05, 4.15)]],
               first_z=3.65, size=[1.45, 1.2], first_size=1.05, callout=(0.0, 5.25), callout_size=0.62),
    False: dict(lens=30, dist=5.6, cx=1.5, cz=1.5, props=[[(3.1, 1.6)], [(2.5, 1.7), (3.7, 1.45)]],
                first_z=1.6, size=[1.1, 0.95], first_size=1.1, callout=(3.1, 2.65), callout_size=0.5),
}


def build_camera(frames: int, vertical: bool, index: int, action: str) -> None:
    fr = FRAME[vertical]
    cam_data = bpy.data.cameras.new("cam")
    cam_data.lens = fr["lens"]
    cam = bpy.data.objects.new("cam", cam_data)
    link(cam)
    bpy.context.scene.camera = cam
    cam.rotation_euler = (math.pi / 2, 0, 0)  # level: verticals stay straight, the horizon sits mid-frame
    side = 1 if index % 2 else -1
    d, cx, cz = fr["dist"], fr["cx"], fr["cz"]
    lift = 0.15 if action == "look_up" else 0.0
    # a slow push in (6% each side of the framing above) with a slight drift, alternating direction scene to scene
    key(cam, "location", 1, (cx + side * 0.25, -d * 1.06, cz))
    key(cam, "location", frames, (cx - side * 0.25, -d * 0.94, cz + lift))
    for fc in _fcurves(cam):
        for kp in fc.keyframe_points:
            kp.interpolation = "SINE"


def _fcurves(ob):
    """An object's animation curves, in Blender 4 (action.fcurves) and Blender 5 (slotted actions)."""
    ad = ob.animation_data
    if not ad or not ad.action:
        return []
    act = ad.action
    if hasattr(act, "fcurves") and len(getattr(act, "fcurves", [])):
        return list(act.fcurves)
    out = []
    for layer in getattr(act, "layers", []):
        for strip in layer.strips:
            slot = getattr(ad, "action_slot", None)
            bag = strip.channelbag(slot) if slot is not None else None
            if bag:
                out.extend(bag.fcurves)
    return out


def _use_gpu(cy) -> None:
    """Cycles on the graphics card when there is one (OptiX > CUDA > HIP > Metal > oneAPI), else the CPU."""
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
    except Exception:
        return
    for kind in ("OPTIX", "CUDA", "HIP", "METAL", "ONEAPI"):
        try:
            prefs.compute_device_type = kind
            prefs.get_devices()
            gpus = [d for d in prefs.devices if d.type == kind]
        except Exception:
            continue
        if gpus:
            for d in prefs.devices:
                d.use = d.type == kind
            cy.device = "GPU"
            print(f"AutoTube: Cycles on {kind}: {', '.join(d.name for d in gpus)}")
            return
    print("AutoTube: no graphics card for Cycles; rendering on the CPU")


def set_render(spec: dict) -> None:
    scene = bpy.context.scene
    scene.render.resolution_x, scene.render.resolution_y = int(spec["width"]), int(spec["height"])
    scene.render.resolution_percentage = 100
    scene.render.fps = int(spec["fps"])
    scene.frame_start, scene.frame_end = 1, int(spec["frames"])
    scene.frame_step = max(1, int(spec.get("frame_step") or 1))  # 2 = "on twos": half the frames to render
    if spec.get("still"):  # the thumbnail: just this one frame of the scene
        scene.frame_start = scene.frame_end = max(1, min(int(spec["frames"]), int(spec["still"])))
        scene.frame_step = 1
    engine = str(spec.get("engine") or "eevee").lower()
    names = {"eevee": ["BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"], "workbench": ["BLENDER_WORKBENCH"],
             "cycles": ["CYCLES"]}.get(engine, ["BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"])
    for n in names + ["BLENDER_WORKBENCH"]:
        try:
            scene.render.engine = n
            break
        except TypeError:
            continue
    samples = int(spec.get("samples") or 16)
    if scene.render.engine.startswith("BLENDER_EEVEE"):
        ee = scene.eevee
        for attr, val in (("taa_render_samples", samples), ("use_gtao", True), ("use_bloom", True),
                          ("use_shadows", True)):
            if hasattr(ee, attr):
                try:
                    setattr(ee, attr, val)
                except Exception:
                    pass
    elif scene.render.engine == "CYCLES":
        cy = scene.cycles
        cy.samples = samples
        for attr, val in (("use_denoising", True), ("use_adaptive_sampling", True), ("adaptive_threshold", 0.05),
                          ("max_bounces", 4), ("diffuse_bounces", 2), ("glossy_bounces", 2),
                          ("transmission_bounces", 2), ("transparent_max_bounces", 4)):
            try:
                setattr(cy, attr, val)  # cartoon sets need few light bounces: much quicker, same look
            except Exception:
                pass
        if spec.get("gpu", True):
            _use_gpu(cy)
    else:  # Workbench: flat-lit but fast, with the materials' own colours
        sh = scene.display.shading
        sh.light, sh.color_type = "STUDIO", "MATERIAL"
        try:
            sh.show_shadows = True
            sh.show_cavity = True
        except Exception:
            pass
        scene.render.film_transparent = False
    try:
        scene.view_settings.view_transform = "AgX"  # bright sets keep their detail instead of burning out
        scene.view_settings.look = "AgX - Punchy"
    except TypeError:
        try:
            scene.view_settings.view_transform = "Filmic"
        except TypeError:
            pass
    img = scene.render.image_settings
    try:
        img.media_type = "IMAGE"  # Blender 5+
    except (AttributeError, TypeError):
        pass
    img.file_format = "PNG"
    img.color_mode = "RGB"
    img.compression = 15
    out = Path(spec["out_dir"])
    out.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(out / "frame_####")


# ------------------------------------------------------------------ the scene

# ------------------------------------------------------------------ explainer scenes
# A scene of a footage video that explains a concept nobody can film (a force, an orbit, a path, a size): the
# subject big in the middle, up to three labels that pop in with lines to it, and one motion that shows the idea.
# Spec keys: diagram (a DIAGRAMS motion), diagram_subject and diagram_second (PROPS), diagram_labels (up to 3).
DIAGRAMS = ("show", "spin", "pull", "push", "orbit", "stretch", "path", "compare", "zoom")
DISCS = {"black_hole", "galaxy"}  # flat models that face the camera: they turn in their own plane
SPACEY = {"black_hole", "galaxy", "planet", "earth", "moon", "sun", "mars", "star", "comet", "asteroid", "satellite",
          "space_station", "rocket", "astronaut", "rover", "telescope", "atom"}
SECOND = {"orbit": {"earth": "satellite", "moon": "satellite", "mars": "satellite", "planet": "moon", "sun": "earth",
                    "black_hole": "star", "star": "planet", "atom": "lightning"},
          "stretch": {}, "path": {}, "compare": {}}
SECOND_DEFAULT = {"orbit": "satellite", "stretch": "astronaut", "path": "rocket", "compare": "earth"}
D_LENS, D_DIST, D_LAYER = 35.0, 10.0, -1.3   # camera lens and final distance; labels float this far in front
# Where things go, in frame units (-1..1 of the half width and height) at the camera's final distance. On a phone
# the subject sits above the middle, clear of the captions (63% down) and of YouTube's buttons; the labels stack
# above it. On a TV the labels are in columns on both sides, clear of the subtitles at the bottom.
D_LAYOUT = {
    # vertical: the subject sits a little low and small so all three labels have clear sky above it
    True: dict(subject=(0.0, 0.0), diameter=0.86, labels=[(-0.5, 0.82), (0.5, 0.82), (0.0, 0.52)],
               label_w=[0.92, 0.92, 1.5], label_size=0.13, wrap=11, ring=0.92,
               compare=((-0.30, 0.0, 1.0), (0.60, -0.06, 0.34))),
    False: dict(subject=(0.0, 0.08), diameter=1.3, labels=[(-0.66, 0.55), (0.66, 0.30), (-0.66, -0.20)],
                label_w=[0.62, 0.62, 0.62], label_size=0.17, wrap=13, ring=0.62, compare=((-0.22, 0.08, 1.0), (0.32, 0.0, 0.34))),
}


def _half(depth: float, vertical: bool) -> tuple[float, float]:
    """Half the visible width and height at `depth` in front of the camera (sensor fits the longer side)."""
    long_half = depth * 18.0 / D_LENS
    return (long_half * 9 / 16, long_half) if vertical else (long_half, long_half * 9 / 16)


def _at(u: float, v: float, y: float, vertical: bool) -> tuple[float, float, float]:
    """The world point at frame position (u, v), `y` deep (0 = the subject's plane), for the final camera."""
    hw, hh = _half(D_DIST + y, vertical)
    return (u * hw, y, v * hh)


def _wrap2(text: str, width: int) -> str:
    """At most two lines of about `width` characters, split between words where it balances best."""
    words = text.split()
    if len(text) <= width or len(words) < 2:
        return text
    best = min(range(1, len(words)), key=lambda i: max(len(" ".join(words[:i])), len(" ".join(words[i:]))))
    return " ".join(words[:best]) + "\n" + " ".join(words[best:])


def _ease(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def _aim(ob, frame: int, vx: float, vz: float) -> None:
    """Turn `ob` about Y so its local +Z points along (vx, vz) in the picture plane."""
    key(ob, "rotation_euler", frame, (0.0, math.atan2(vx, vz), 0.0))


def _pop(ob, start: int, size: float, fps: int) -> None:
    pop = max(2, int(0.3 * fps))
    key(ob, "scale", 1, (0.001,) * 3)
    if start > 1:
        key(ob, "scale", start, (0.001,) * 3)
    for j in range(1, pop + 1, 2):
        s = max(0.001, ease_out_back(j / pop)) * size
        key(ob, "scale", start + j, (s, s, s))
    key(ob, "scale", start + pop, (size,) * 3)


def _arrow(name: str, mat, parent, length: float, width: float):
    """An arrow along local +Z, its tip at the origin."""
    mesh_obj(name + "_shaft", "cylinder", mat, parent, (0, 0, -length * 0.62), (width, width, length * 0.38), seg=12)
    mesh_obj(name + "_head", "cone", mat, parent, (0, 0, -length * 0.12), (width * 2.6,) * 2 + (length * 0.12,),
             seg=16)


def _label(k: int, text: str, pos, size: float, max_w: float, font, start: int, fps: int, target, vertical: bool):
    """A label with a dark plate, popping in at `start`, and a line that then grows to `target` (x, z)."""
    white = material(f"label_txt{k}", WHITE, emit=0.6, rough=0.4)
    holder = empty(f"label{k}", loc=pos)
    txt = text_obj(f"label{k}_t", text, white, font, size, 0.02, holder)
    bpy.context.view_layer.update()
    tw, th = txt.dimensions[0], txt.dimensions[1]
    if tw > max_w:
        txt.scale = (max_w / tw,) * 3
        tw, th = max_w, th * max_w / tw if tw else th
    pad = size * 0.28
    mesh_obj(f"label{k}_plate", "cube", material(f"label_plate{k}", (0.015, 0.015, 0.03), rough=0.6), holder,
             (0, 0.06, 0), (tw / 2 + pad, 0.02, th / 2 + pad * 0.8))
    mesh_obj(f"label{k}_edge", "cube", material(f"label_edge{k}", ACCENT, emit=1.5), holder,
             (0, 0.05, -(th / 2 + pad * 0.8)), (tw / 2 + pad, 0.025, size * 0.035))
    _pop(holder, start, 1.0, fps)
    # the line: from the plate's edge facing the target to the target, growing after the label is in
    x0, y0, z0 = pos
    tx, tz = target
    if vertical or abs(tx - x0) < 1e-6:
        ax, az = x0, z0 - (th / 2 + pad) if tz < z0 else z0 + (th / 2 + pad)
    else:
        ax, az = (x0 + (tw / 2 + pad)) if tx > x0 else (x0 - (tw / 2 + pad)), z0
    vx, vz = tx - ax, tz - az
    length = math.hypot(vx, vz)
    if length < 0.15:
        return
    line_mat = material(f"leader{k}", ACCENT, emit=2.0)
    root = empty(f"leader{k}", loc=(ax, y0 + 0.02, az))
    root.rotation_euler = (0.0, math.atan2(vx, vz), 0.0)
    mesh_obj(f"leader{k}_line", "cylinder", line_mat, root, (0, 0, length / 2), (size * 0.05, size * 0.05, length / 2),
             seg=8)
    dot = mesh_obj(f"leader{k}_dot", "sphere", line_mat, root, (0, 0, length), (size * 0.16,) * 3, seg=16, rings=8)
    grow = start + max(2, int(0.3 * fps))
    key(root, "scale", 1, (1, 1, 0.001))
    key(root, "scale", grow, (1, 1, 0.001))
    key(root, "scale", grow + max(2, int(0.35 * fps)), (1, 1, 1))
    dot.scale = (size * 0.16,) * 3


def build_diagram(spec: dict) -> None:
    sc = spec["scene"]
    frames, fps = int(spec["frames"]), int(spec["fps"])
    vertical = int(spec["height"]) > int(spec["width"])
    index = int(spec.get("index") or 0)
    rng = random.Random(int(spec.get("seed") or 0) * 100 + index)
    font = None
    if spec.get("font") and Path(spec["font"]).exists():
        try:
            font = bpy.data.fonts.load(spec["font"])
        except Exception:
            font = None
    motion = str(sc.get("diagram") or "show").lower()
    motion = motion if motion in DIAGRAMS else "show"
    subject = str(sc.get("diagram_subject") or "").lower() or "planet"
    second = str(sc.get("diagram_second") or "").lower() or SECOND.get(motion, {}).get(
        subject, SECOND_DEFAULT.get(motion, ""))
    L = D_LAYOUT[vertical]
    labels = [_wrap2(" ".join(str(t).split()).upper()[:28], L["wrap"])
              for t in (sc.get("diagram_labels") or []) if str(t).strip()][:3]
    secs = frames / fps

    set_render(spec)
    setting = "space" if subject in SPACEY else "void"
    build_set(setting, rng, vertical, bare=True)
    build_lights(setting)
    star = material("starlight", (1, 1, 1), emit=10.0)
    for _ in range(160 if setting == "space" else 0):  # stars all round, behind everything
        mesh_obj("star", "ico", star, loc=(rng.uniform(-30, 30), rng.uniform(40, 60), rng.uniform(-40, 40)),
                 scale=(rng.choice([0.05, 0.07, 0.1, 0.13]),) * 3, sub=1)

    hw0, _ = _half(D_DIST, vertical)
    radius = L["diameter"] * hw0 / 2 if vertical else L["diameter"] * _half(D_DIST, vertical)[1] / 2
    sx, _, sz = _at(*L["subject"], 0.0, vertical)
    size = radius * 2
    if motion == "compare":
        sx, _, sz = _at(L["compare"][0][0], L["compare"][0][1], 0.0, vertical)
        size = radius * 2 * L["compare"][0][2]
    holder = empty("subject", loc=(sx, 0, sz))
    build_prop(subject, font, holder)
    _pop(holder, 1, size, fps)

    # the subject's own slow movement: discs swirl in their plane, everything else turns a little
    swirl = (2.0 if motion == "spin" else 0.35) if subject in DISCS else 0.0
    turn = (1.2 if motion == "spin" else 0.25) if subject not in DISCS else 0.0
    for f in range(1, frames + 1, 3):
        t = f / fps
        key(holder, "rotation_euler", f, (0.0, -swirl * t, turn * t if motion == "spin" else 0.2 * math.sin(t * 0.9)))

    targets = [(sx, sz)] * 3
    if motion in ("pull", "push"):
        inward = motion == "pull"
        mat = material("force", (0.25, 0.8, 1.0) if inward else (1.0, 0.5, 0.1), emit=3.0)
        r_far = radius * (1.5 if vertical else 1.6)
        r_near = radius * 1.12
        n, cycle = 8, 1.1
        for k in range(n):
            a = 2 * math.pi * k / n + math.pi / n
            ob = empty(f"arrow{k}")
            _arrow(f"arrow{k}", mat, ob, radius * 0.42, radius * 0.035)
            direction = (-math.cos(a), -math.sin(a)) if inward else (math.cos(a), math.sin(a))
            ob.rotation_euler = (0.0, math.atan2(*direction), 0.0)
            for f in range(1, frames + 1, 2):
                ph = ((f / fps) / cycle + k * 0.07) % 1.0
                d = r_far + (r_near - r_far) * ph if inward else r_near + (r_far - r_near) * ph
                key(ob, "location", f, (sx + math.cos(a) * d, -0.25, sz + math.sin(a) * d))
                s = math.sin(math.pi * ph) ** 0.6 + 0.001
                key(ob, "scale", f, (s, s, s))
    elif motion == "orbit":
        R = (L["ring"] * hw0 if vertical else radius * 2.1)
        tilt, psi = math.radians(16), math.radians(-12)
        ring_mat = material("orbit_ring", (0.85, 0.9, 1.0), emit=1.2)
        mesh_obj("orbit_ring", "torus", ring_mat, None, (sx, 0, sz), (R, R, R), (math.pi / 2 - tilt, 0, psi),
                 major=1.0, minor=0.01)
        moon = empty("orbiter")
        build_prop(second, font, moon)
        period = max(2.5, min(5.0, secs * 0.8))
        o_size = radius * 0.42
        for f in range(1, frames + 1, 2):
            th = 2 * math.pi * (f / fps) / period + 0.6
            # a point of the ring: a circle in the picture plane, tipped back by `tilt`, turned by `psi`
            x, y, z = R * math.cos(th), R * math.sin(th) * math.sin(tilt), R * math.sin(th) * math.cos(tilt)
            x, z = x * math.cos(psi) + z * math.sin(psi), -x * math.sin(psi) + z * math.cos(psi)
            key(moon, "location", f, (sx + x, y, sz + z))
        _pop(moon, int(0.25 * fps) + 1, o_size, fps)
    elif motion == "stretch":
        start = (sx + radius * 1.75, sz + radius * 1.95) if vertical else (sx + radius * 2.4, sz + radius * 1.4)
        end = (sx + radius * 0.62, sz + radius * 0.62)
        vx, vz = sx - start[0], sz - start[1]
        phi = math.atan2(vx, vz)
        rig = empty("stretch_rig")
        rig.rotation_euler = (0.0, phi, 0.0)
        body = empty("stretch_body", rig)
        body.rotation_euler = (0.0, -phi, 0.0)  # the model stays upright; the rig stretches it toward the subject
        build_prop(second, font, body)
        base = radius * 0.55
        for f in range(1, frames + 1, 2):
            u = min(1.0, (f / fps) / max(0.5, secs * 0.92)) ** 1.6
            x, z = start[0] + (end[0] - start[0]) * u, start[1] + (end[1] - start[1]) * u
            st = 1.0 + 2.6 * u ** 2.2
            key(rig, "location", f, (x, -0.4, z))
            key(rig, "scale", f, (base / math.sqrt(st), base / math.sqrt(st), base * st))
    elif motion == "path":
        k = 1.0 if vertical else 1.35
        p0 = (sx - radius * 1.5 * k, sz - radius * 1.9)
        p1 = (sx + radius * 3.6 * k, sz + radius * 0.2)
        p2 = (sx - radius * 1.4 * k, sz + radius * 2.0)
        if not vertical:
            p0, p2 = (p0[0], sz - radius * 1.3), (p2[0], sz + radius * 1.3)
        bez = lambda u: ((1 - u) ** 2 * p0[0] + 2 * u * (1 - u) * p1[0] + u * u * p2[0],  # noqa: E731
                         (1 - u) ** 2 * p0[1] + 2 * u * (1 - u) * p1[1] + u * u * p2[1])
        mover = empty("mover")
        build_prop(second, font, mover)
        trail = material("trail", ACCENT, emit=2.5)
        travel = max(0.5, secs * 0.9)
        n = 34
        for j in range(n):
            u = (j + 0.5) / n
            x, z = bez(u)
            dot = mesh_obj(f"trail{j}", "sphere", trail, None, (x, -0.1, z), (radius * 0.03,) * 3, seg=12, rings=6)
            f0 = int(u * travel * fps) + 1
            key(dot, "scale", 1, (0.001,) * 3)
            key(dot, "scale", f0, (0.001,) * 3)
            key(dot, "scale", f0 + 2, (radius * 0.03,) * 3)
        for f in range(1, frames + 1, 2):
            u = min(1.0, (f / fps) / travel)
            x, z = bez(u)
            x2, z2 = bez(min(1.0, u + 0.01))
            key(mover, "location", f, (x, -0.1, z))
            if (x2, z2) != (x, z):
                _aim(mover, f, x2 - x, z2 - z)
        mover.scale = (radius * 0.5,) * 3
    elif motion == "compare":
        cx, _, cz = _at(L["compare"][1][0], L["compare"][1][1], 0.0, vertical)
        other = empty("other", loc=(cx, 0, cz))
        build_prop(second, font, other)
        _pop(other, int(0.45 * fps) + 1, radius * 2 * L["compare"][1][2], fps)
        targets = [(sx, sz), (cx, cz), (sx, sz)]

    # labels: in the order the narration names them, spread over the scene
    for k, text in enumerate(labels):
        u, v = L["labels"][k]
        hw, hh = _half(D_DIST + D_LAYER, vertical)
        pos = (u * hw, D_LAYER, v * hh)
        start = int(max(0.35, min(secs - 0.8, secs * (0.15 + 0.24 * k))) * fps) + 1
        tx, tz = targets[k]
        # the line ends on the subject's rim, toward the label, drawn in the label layer so it lands on it
        ang = math.atan2(pos[2] - tz * (D_DIST + D_LAYER) / D_DIST, pos[0] - tx * (D_DIST + D_LAYER) / D_DIST)
        r_here = (radius * (L["compare"][1][2] if (motion == "compare" and k == 1) else 1.0) * 0.8)
        end = ((tx + r_here * math.cos(ang)) * (D_DIST + D_LAYER) / D_DIST,
               (tz + r_here * math.sin(ang)) * (D_DIST + D_LAYER) / D_DIST)
        _label(k, text, pos, L["label_size"] * hh, L["label_w"][k] * hw, font, start, fps, end, vertical)

    # camera: level, a slow push in (zoom: a long dive that settles before the labels come)
    cam_data = bpy.data.cameras.new("cam")
    cam_data.lens = D_LENS
    cam = bpy.data.objects.new("cam", cam_data)
    link(cam)
    bpy.context.scene.camera = cam
    cam.rotation_euler = (math.pi / 2, 0, 0)
    if motion == "zoom":
        key(cam, "location", 1, (0, -D_DIST * 1.7, 0))
        key(cam, "location", max(2, int(frames * 0.5)), (0, -D_DIST, 0))
        key(cam, "location", frames, (0, -D_DIST * 0.97, 0))
    else:
        key(cam, "location", 1, (0, -D_DIST * 1.05, 0))
        key(cam, "location", frames, (0, -D_DIST, 0))
    for fc in _fcurves(cam):
        for kp in fc.keyframe_points:
            kp.interpolation = "SINE"


def build(spec: dict) -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for ob in list(bpy.data.objects):  # the bpy module can keep the default cube, light and camera
        bpy.data.objects.remove(ob, do_unlink=True)
    if (spec.get("scene") or {}).get("diagram"):  # an explainer scene in a footage video
        build_diagram(spec)
        return
    sc = spec["scene"]
    setting = sc.get("setting") or "void"
    action = sc.get("action") or "stand"
    mood = sc.get("mood") or "neutral"
    frames, fps = int(spec["frames"]), int(spec["fps"])
    vertical = int(spec["height"]) > int(spec["width"])
    index = int(spec.get("index") or 0)
    rng = random.Random(int(spec.get("seed") or 0) * 100 + index)
    font = None
    if spec.get("font") and Path(spec["font"]).exists():
        try:
            font = bpy.data.fonts.load(spec["font"])
        except Exception:
            font = None

    set_render(spec)
    set_spec = build_set(setting, rng, vertical)
    build_lights(setting)
    floating = set_spec["ground"] is None

    # "you", and up to two others reacting
    walk = action in ("walk", "run")
    span = 0.9 if vertical else 0.8
    x0, x1 = (-span, span) if walk else (0.0, 0.0)
    you = Figure("you", INK, 2.0)
    you.mood(mood)
    you.animate("float" if floating and action == "stand" else action, frames, fps, x0, x1)
    react = {"scared": ("shock", "scared"), "surprised": ("shock", "surprised"), "happy": ("cheer", "happy"),
             "sad": ("stand", "sad"), "angry": ("point", "angry")}
    others = max(0, min(2, int(sc.get("others") or 0)))
    spots = [(-1.3, 1.2), (1.4, 1.6)] if vertical else [(-1.2, 1.0), (1.2, 1.4)]
    for k in range(others):
        o_act, o_mood = react.get(mood, [("stand", "neutral"), ("think", "neutral"), ("point", "neutral")][(index + k) % 3])
        x, y = spots[k]
        o = Figure(f"other{k}", OTHER_INK[k % 2], 1.75, loc=(x, y, 0))
        o.root.rotation_euler = (0, 0, -0.5 if x < 0 else 0.5)  # turned towards "you"
        o.mood(o_mood)
        o.animate(o_act, frames, fps, x, x, phase=k * 0.7)

    # props pop in one after another, then float and turn
    from_names = [p for p in (sc.get("props") or []) if isinstance(p, str)][:2]
    fr = FRAME[vertical]
    slots = list(fr["props"][0 if len(from_names) <= 1 else 1])
    first = index == 0
    if first:  # the hook text fills the top of the first scene: its icons sit smaller, under it
        slots = [(x, fr["first_z"]) for x, _ in slots]
    for k, name in enumerate(from_names):
        holder = empty(f"prop_{name}", loc=(slots[k][0], -0.4, slots[k][1]))
        size = fr["first_size"] if first else fr["size"][0 if len(from_names) <= 1 else 1]
        build_prop(name, font, holder)
        start = int((0.15 + k * 0.25) * fps) + 1
        pop = max(2, int(0.35 * fps))
        key(holder, "scale", 1, (0.001,) * 3)
        if start > 1:
            key(holder, "scale", start, (0.001,) * 3)
        for j in range(1, pop + 1, 2):
            s = max(0.001, ease_out_back(j / pop)) * size
            key(holder, "scale", start + j, (s, s, s))
        key(holder, "scale", start + pop, (size,) * 3)
        spin = 0.35 if name in ("planet", "earth", "moon", "mars", "atom", "satellite", "star",
                                "space_station", "asteroid") else 0.12
        if name in ("galaxy", "black_hole"):  # discs that face the camera: turning them would show their edge
            spin = 0.04
        for f in range(1, frames + 1, 6):
            t = f / fps
            key(holder, "location", f, (slots[k][0], -0.4, slots[k][1] + 0.08 * math.sin(t * 2.1 + k)))
            key(holder, "rotation_euler", f, (0.0, 0.0, spin * math.sin(t * 0.8 + k) * (2.0 if spin > 0.2 else 1.0)))

    # the callout: a big extruded number or word, popping in
    callout = " ".join(str(sc.get("callout") or "").split())[:24].upper()
    if callout and not spec.get("no_callout"):  # the thumbnail has its own big text instead
        col = ACCENT
        if callout.startswith("+"):
            col = (0.15, 0.95, 0.35)
        elif callout.startswith("-"):
            col = (1.0, 0.22, 0.18)
        mat = material("callout", col, emit=0.12, rough=0.35)
        size = fr["callout_size"] * min(1.0, 9.0 / max(6, len(callout)))
        x, z = fr["callout"]
        holder = empty("callout_holder", loc=(x, -0.6, z))
        txt = text_obj("callout", callout, mat, font, size, 0.05, holder)
        bpy.context.view_layer.update()
        tw, th = txt.dimensions[0], txt.dimensions[1]
        # a dark plate behind it, so it reads on bright skies and walls too (the 2D engine draws a box as well)
        mesh_obj("callout_plate", "cube", material("callout_plate", (0.015, 0.015, 0.025), rough=0.6), holder,
                 (0, 0.08, 0), (tw / 2 + 0.16 * size / 0.6, 0.02, th / 2 + 0.1 * size / 0.6))
        start = int(min(0.6, frames / fps * 0.25) * fps) + 1
        pop = max(2, int(0.3 * fps))
        key(holder, "scale", 1, (0.001,) * 3)
        key(holder, "scale", start, (0.001,) * 3)
        for j in range(1, pop + 1, 2):
            s = max(0.001, ease_out_back(j / pop))
            key(holder, "scale", start + j, (s, s, s))
        key(holder, "scale", start + pop, (1, 1, 1))

    build_camera(frames, vertical, index, action)


def main() -> None:
    spec = _args()
    build(spec)
    bpy.ops.render.render(animation=True, write_still=False)


if __name__ == "__main__":
    main()
