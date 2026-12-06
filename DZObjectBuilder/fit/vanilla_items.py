# Vanilla library part of the ITEM kind: the hand grips of vanilla items.
#
# A held item is drawn at the grip bone with one fixed engine matrix (see utilities/grip.py), so
# where the hand holds it depends only on where the model sits around its own origin, plus the
# hand pose (an ik/gear .anm) the class registers in DayZPlayerCfgBase with
# AddItemInHandsProfileIK. The ITEM kind moves a new model into the frame of the most similar
# vanilla item and registers that item's pose for the new class.
#
# This builder writes item_grips.json: for each vanilla item below, its group (which item
# categories may borrow it), the .asi and .anm it registers, its model, and the bounding box and
# 400 surface points of its first resolution LOD in P3D coordinates (x, y up, z). Read from:
#
#   P:\scripts\4_World\entities\manbase\dayzplayer\dayzplayercfgbase.c   asi + anm per class
#   P:\DZ\gear\*\config.cpp                                             model of the class (with inheritance)
#   the model itself (binarized ODOL, converted by the library)


import os
import re

import numpy as np

from . import library


# The vanilla items the grip search may pick, and which item categories may borrow each one.
# Hand picked (DayZ Model Tools' list): one-handed items with distinct shapes and sizes.
GRIP_ITEMS = (
    ('BoxCerealCrunchin', 'FOOD'), ('BakedBeansCan', 'FOOD'), ('TunaCan', 'FOOD'), ('SardinesCan', 'FOOD'),
    ('Zagorky_ColorBase', 'FOOD'), ('Crackers', 'FOOD'), ('Rice', 'FOOD'), ('PowderedMilk', 'FOOD'),
    ('Marmalade', 'FOOD'), ('Honey', 'FOOD'), ('Apple', 'FOOD'), ('Banana', 'FOOD'), ('Snack_ColorBase', 'FOOD'),
    ('WaterBottle', 'DRINK'), ('Canteen', 'DRINK'), ('GlassBottle', 'DRINK'), ('SodaCan_ColorBase', 'DRINK'),
    ('FilteringBottle', 'DRINK'),
    ('BandageDressing', 'BANDAGE'), ('Rag', 'BANDAGE'),
    ('PainkillerTablets', 'PILLS'), ('VitaminBottle', 'PILLS'), ('CharcoalTablets', 'PILLS'),
    ('TetracyclineAntibiotics', 'PILLS'),
    ('Pen_ColorBase', 'GENERIC'), ('Cassette', 'GENERIC'), ('AlarmClock_ColorBase', 'GENERIC'), ('KitchenTimer', 'GENERIC'),
    ('Paper', 'GENERIC'), ('DuctTape', 'GENERIC'), ('SmallStone', 'GENERIC'), ('Battery9V', 'GENERIC'),
    ('Spraycan_ColorBase', 'GENERIC'), ('NailBox', 'GENERIC'), ('Bear_ColorBase', 'GENERIC'), ('PersonalRadio', 'GENERIC'),
    ('Thermometer', 'GENERIC'), ('MessTin', 'GENERIC'), ('Pliers', 'GENERIC'), ('Lockpick', 'GENERIC'),
    ('SewingKit', 'GENERIC'), ('ElectronicRepairKit', 'GENERIC'), ('Heatpack', 'GENERIC'), ('CanOpener', 'GENERIC'),
    ('PunchedCard', 'GENERIC'),
    ('SmallProtectorCase', 'CASE'), ('FirstAidKit', 'CASE'), ('AmmoBox', 'CASE'),
)

PLAYER_CFG = r"scripts\4_World\entities\manbase\dayzplayer\dayzplayercfgbase.c"
CONFIG_FOLDERS = (r"DZ\gear",)
SURFACE_POINTS = 400

_PROFILE = re.compile(r'AddItemInHandsProfileIK\s*\(\s*"([^"]+)"\s*,\s*"([^"]+)"\s*,\s*\w+\s*,\s*"([^"]+)"')


def hand_profiles(text):
    """{class: (asi, anm)} of every AddItemInHandsProfileIK call (the first one of a class wins, as in game)."""

    out = {}
    for line in text.splitlines():
        code = line.split("//", 1)[0]
        match = _PROFILE.search(code)
        if match and match.group(1) not in out:
            out[match.group(1)] = (match.group(2), match.group(3))

    return out


_TOKENS = re.compile(r'"(?:[^"]|"")*"|//[^\n]*|/\*.*?\*/|\bclass\s+(\w+)\s*(?::\s*(\w+))?\s*([{;])|([{}])|\bmodel\s*=\s*"([^"]*)"', re.S)


def config_classes(text, into=None):
    """{class: (parent, model)} of the classes directly in CfgVehicles of a config.cpp text."""

    out = {} if into is None else into
    stack = []
    for match in _TOKENS.finditer(text):
        name, parent, end, brace, model = match.group(1), match.group(2), match.group(3), match.group(4), match.group(5)
        if name:
            if end == "{":
                stack.append(name)
                if len(stack) == 2 and stack[0].lower() == "cfgvehicles":
                    previous = out.get(name, ("", ""))
                    out[name] = (parent or previous[0], previous[1])
            continue
        if brace == "{":
            stack.append(None)
        elif brace == "}":
            if stack:
                stack.pop()
        elif model is not None and len(stack) == 2 and stack[0] and stack[0].lower() == "cfgvehicles" and stack[1]:
            parent = out.get(stack[1], ("", ""))[0]
            out[stack[1]] = (parent, model)

    return out


def model_of(classes, name):
    """Model of a class, following its parents."""

    seen = set()
    while name and name not in seen:
        seen.add(name)
        parent, model = classes.get(name, ("", ""))
        if model:
            return model
        name = parent

    return ""


def surface_points(points, faces, count=SURFACE_POINTS):
    """Area weighted random points on the surface (fixed seed, same as the fit code uses)."""

    V = np.asarray(points, float)
    if not len(faces):
        return V[:: max(1, len(V) // count)][:count]

    T = V[np.asarray(faces, int)]
    area = 0.5 * np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1)
    if area.sum() <= 0:
        return V[:: max(1, len(V) // count)][:count]

    rng = np.random.default_rng(7)
    pick = rng.choice(len(T), size=count, p=area / area.sum())
    r1 = np.sqrt(rng.random(count))
    r2 = rng.random(count)
    return T[pick, 0] * (1 - r1)[:, None] + T[pick, 1] * (r1 * (1 - r2))[:, None] + T[pick, 2] * (r1 * r2)[:, None]


def first_resolution(model):
    from . import p3d as P

    lods = [lod for lod in model.lods if P.lod_type(lod.resolution) == 'RESOLUTION' and lod.points]
    if not lods:
        raise RuntimeError("no visual LOD")

    return min(lods, key=lambda lod: lod.resolution)


@library.builder("item_grips", "Item grips", "How the hand holds vanilla items: hand pose and shape of each, for the item grip choice",
                 ["item_grips.json"], order=10)
def build_item_grips(ctx):
    cfg = ctx.resolve(PLAYER_CFG)
    if not cfg:
        raise FileNotFoundError("%s not found under the project root (unpack the game scripts to P:\\scripts)" % PLAYER_CFG)

    with open(cfg, encoding="utf8", errors="replace") as handle:
        profiles = hand_profiles(handle.read())

    classes = {}
    for folder in CONFIG_FOLDERS:
        root = ctx.resolve(folder)
        if not root:
            continue
        for current, _dirs, files in os.walk(root):
            for name in files:
                if name.lower() == "config.cpp":
                    with open(os.path.join(current, name), encoding="utf8", errors="replace") as handle:
                        config_classes(handle.read(), classes)

    out = {}
    skipped = []
    for name, group in GRIP_ITEMS:
        profile = profiles.get(name)
        model_path = model_of(classes, name)
        if not profile or not model_path:
            skipped.append("%s (%s)" % (name, "no hand pose" if not profile else "no model"))
            continue

        try:
            lod = first_resolution(ctx.read_p3d(model_path.lstrip("\\")))
        except Exception as error:
            skipped.append("%s (%s)" % (name, error))
            continue

        V = np.array(lod.points, float)
        tris = [(face.vertices[0], face.vertices[k], face.vertices[k + 1]) for face in lod.faces for k in range(1, len(face.vertices) - 1)]
        surface = surface_points(V, tris)
        lo = V.min(0)
        hi = V.max(0)
        out[name] = {
            'group': group,
            'asi': profile[0],
            'anm': profile[1],
            'model': model_path,
            'dims': [round(float(x), 4) for x in hi - lo],
            'lo': [round(float(x), 4) for x in lo],
            'hi': [round(float(x), 4) for x in hi],
            'surface': [[round(float(x), 4) for x in point] for point in surface],
        }

    for line in skipped:
        ctx.log("Item grips: skipped %s" % line)

    if not out:
        raise RuntimeError("no vanilla item could be read (%s)" % "; ".join(skipped[:3]))

    library.save_json("item_grips.json", out)
