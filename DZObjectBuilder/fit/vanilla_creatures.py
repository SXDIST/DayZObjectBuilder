# Vanilla library parts of the CREATURE kind, and the infected collision template.
#
#   creature_templates     creature_templates.json + creatures/<KEY>.p3d for each template of
#                          creature_templates.VANILLA: the skeleton, the joints worked out from the
#                          bone weights of the vanilla model, the model.cfg skeleton text and sections,
#                          the class a new creature inherits, and the special LODs (Geometry, Memory,
#                          LandContact, View and Fire Geometry, with their bone weights) the built
#                          creature takes over unchanged.
#
#   infected_special_lods  InfectedSpecialLODs.p3d + InfectedSpecialLODs.json: the Geometry, Memory,
#                          View Geometry and Fire Geometry of a vanilla infected without its weapon
#                          proxies, and the bounds of that infected's body, for fitting the LODs to
#                          another humanoid by its bounding box (the "Infected" collision mode).
#
# Read from the binarized vanilla models under P:\DZ (skeleton and sections straight from the ODOL,
# geometry through the library's ODOL -> MLOD conversion, which joins the bone weights onto the bone
# selections) and the CfgPatches of the config.cpp beside each model.


import os
import re

import numpy as np

from . import library


INFECTED_SOURCE = r"DZ\characters\zombies\citizenA_skinny_m.p3d"
INFECTED_KEEP = ('GEOMETRY', 'MEMORY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY')


def read_odol(real_path):
    from ..io import data_p3d_odol as odol

    with open(real_path, "rb") as file:
        return odol.ODOL_File.read(file)


def skeleton_cfg(name, bones, parents, discrete=False):
    """One CfgSkeletons class, laid out as in a vanilla model.cfg."""

    pairs = ",\n".join('\t\t\t"%s", "%s"' % (bone, parent) for bone, parent in zip(bones, parents))
    return ('\tclass %s\n\t{\n\t\tIsDiscrete = %d;\n\t\tSkeletonInherit = "";\n\t\tSkeletonBones[] =\n\t\t{\n%s\n\t\t};\n\t};'
            % (name, int(bool(discrete)), pairs))


def patch_name(ctx, game_path):
    """CfgPatches class of the config.cpp nearest above the model ("" when none)."""

    folder = os.path.dirname(ctx.resolve(game_path))
    root = ctx.resolve("DZ")
    while folder and len(folder) >= len(root):
        config = os.path.join(folder, "config.cpp")
        if os.path.isfile(config):
            with open(config, encoding="utf8", errors="replace") as handle:
                match = re.search(r'class\s+CfgPatches\s*\{\s*class\s+(\w+)', handle.read())
            if match:
                return match.group(1)
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent

    return ""


def strip_proxies(lod):
    """Remove proxy triangles (weapon proxies of the infected) and their selections, in place."""

    from . import p3d as P

    proxy = [selection for selection in lod.selections if selection.name.lower().startswith("proxy:")]
    if not proxy:
        return lod

    drop_faces = set()
    for selection in proxy:
        drop_faces.update(index for index, flag in enumerate(selection.face_selected) if flag)
    keep_faces = [index for index in range(len(lod.faces)) if index not in drop_faces]
    used = {vertex for index in keep_faces for vertex in lod.faces[index].vertices}
    gone = {vertex for index in drop_faces for vertex in lod.faces[index].vertices} - used
    keep_points = [index for index in range(len(lod.points)) if index not in gone]
    point_map = {old: new for new, old in enumerate(keep_points)}

    uv_sets = {}
    for key, values in lod.uv_sets.items():
        corners = []
        position = 0
        for index, face in enumerate(lod.faces):
            count = len(face.vertices)
            if index not in drop_faces:
                corners.extend(values[position:position + count])
            position += count
        uv_sets[key] = corners

    faces = []
    for index in keep_faces:
        face = lod.faces[index]
        faces.append(P.Face([point_map[vertex] for vertex in face.vertices], face.normal_indices, face.uvs, face.flags, face.texture, face.material))

    selections = []
    for selection in lod.selections:
        if selection in proxy:
            continue
        weights = bytes(selection.point_weights[index] if index < len(selection.point_weights) else 0 for index in keep_points)
        flags = bytes(selection.face_selected[index] if index < len(selection.face_selected) else 0 for index in keep_faces)
        selections.append(P.Selection(selection.name, weights, flags))

    lod.points = [lod.points[index] for index in keep_points]
    lod.point_flags = [lod.point_flags[index] for index in keep_points] if lod.point_flags else []
    if lod.mass:
        lod.mass = [lod.mass[index] for index in keep_points]
    lod.faces = faces
    lod.uv_sets = uv_sets
    lod.selections = selections
    lod.sharp_edges = [(point_map[a], point_map[b]) for a, b in lod.sharp_edges if a in point_map and b in point_map]
    return lod


def body_bounds(lod):
    """Bounds (P3D coordinates) of a visual LOD without its proxy triangles."""

    proxied = set()
    for selection in lod.selections:
        if selection.name.lower().startswith("proxy:"):
            for index, flag in enumerate(selection.face_selected):
                if flag and index < len(lod.faces):
                    proxied.update(lod.faces[index].vertices)
    points = [point for index, point in enumerate(lod.points) if index not in proxied] or lod.points
    V = np.array(points, float)
    return V.min(0), V.max(0)


@library.builder("creature_templates", "Creature templates",
                 "Skeleton, joints and collision of the vanilla infected and animals a new creature is fitted to",
                 ["creature_templates.json"], order=40)
def build_creature_templates(ctx):
    from . import p3d as P
    from . import creature_templates as CT
    from ..io import mcfg_from_odol

    out = {}
    skipped = []
    for key, kind, cls, game_path in CT.VANILLA:
        real = ctx.resolve(game_path)
        if not real:
            skipped.append("%s (%s not found)" % (key, game_path))
            continue

        odol_file = read_odol(real)
        bones = list(odol_file.skeleton.bones)
        parents = list(odol_file.skeleton.parents)
        if not bones:
            skipped.append("%s (no skeleton)" % key)
            continue

        model = ctx.read_p3d(real)
        visual = [lod for lod in model.lods if P.lod_type(lod.resolution) == 'RESOLUTION' and lod.points]
        if not visual:
            skipped.append("%s (no visual LOD)" % key)
            continue
        lod0 = min(visual, key=lambda lod: lod.resolution)
        V, W = CT.lod_weights(lod0, bones)
        rig = CT.reference_rig(V, W, bones, parents)

        special = P.P3D([lod for lod in model.lods if P.lod_type(lod.resolution) in CT.SPECIAL_KEEP])
        target = ctx.path("creatures/%s.p3d" % key)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        P.write_p3d(special, target + ".part")
        os.replace(target + ".part", target)

        lo = V.min(0)
        hi = V.max(0)
        out[key] = {
            'kind': kind, 'class': cls, 'model': game_path, 'patch': patch_name(ctx, game_path),
            'skeleton': odol_file.skeleton.name,
            'skeleton_cfg': skeleton_cfg(odol_file.skeleton.name, bones, parents, odol_file.skeleton.is_discrete),
            'sections': mcfg_from_odol.sections(odol_file), 'bones': bones, 'parents': parents, 'rig': rig,
            'bbox': [[float(x) for x in lo], [float(x) for x in hi]],
        }
        ctx.log("Creature %s: %d bones, %d weighted, %d special LODs" % (key, len(bones), len(rig), len(special.lods)))

    for line in skipped:
        ctx.log("Creature templates: skipped %s" % line)

    if not out:
        raise RuntimeError("no vanilla creature could be read (%s)" % "; ".join(skipped[:3]))

    library.save_json("creature_templates.json", out)


@library.builder("infected_special_lods", "Infected collision",
                 "Geometry, Memory, View and Fire Geometry of a vanilla infected, for humanoid collision",
                 ["InfectedSpecialLODs.p3d", "InfectedSpecialLODs.json"], order=41)
def build_infected_special_lods(ctx):
    from . import p3d as P

    real = ctx.resolve(INFECTED_SOURCE)
    if not real:
        raise FileNotFoundError("%s not found under the project root" % INFECTED_SOURCE)

    model = ctx.read_p3d(real)
    visual = [lod for lod in model.lods if P.lod_type(lod.resolution) == 'RESOLUTION' and lod.points]
    if not visual:
        raise RuntimeError("%s has no visual LOD" % INFECTED_SOURCE)
    lo, hi = body_bounds(min(visual, key=lambda lod: lod.resolution))

    lods = []
    for name in INFECTED_KEEP:
        lod = next((lod for lod in model.lods if P.lod_type(lod.resolution) == name), None)
        if lod is None:
            raise RuntimeError("%s has no %s LOD" % (INFECTED_SOURCE, name))
        lods.append(strip_proxies(lod))

    target = ctx.path("InfectedSpecialLODs.p3d")
    P.write_p3d(P.P3D(lods), target + ".part")
    os.replace(target + ".part", target)

    library.save_json("InfectedSpecialLODs.json", {
        'source': INFECTED_SOURCE,
        'lods': list(INFECTED_KEEP),
        # Body of the visual LOD (without weapon proxies), Blender axes (x, y forward/back, z up)
        'reference_min': [float(lo[0]), float(lo[2]), float(lo[1])],
        'reference_max': [float(hi[0]), float(hi[2]), float(hi[1])],
    })
