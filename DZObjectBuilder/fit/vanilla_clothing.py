# Vanilla library parts of the clothing kind, built from the user's own unpacked game data.
#
# DayZ Model Tools shipped two files derived from Bohemia's character models:
#
#   DayzSkeleton.p3d   the reference body the clothing fit measures against and copies the skin
#                      weights from. It is the vanilla male character put together from its parts:
#                      the head (heads\m_Adam.p3d), the underwear torso (tops\torso3_m.p3d), the
#                      underwear legs (pants\legs3_m.p3d), the bare feet (shoes\feet3_m.p3d) and the
#                      bare hands (gloves\hands3_m.p3d), each at its first resolution LOD, with only
#                      the 44 bone selections of the clothing skeleton kept (no finger bones).
#   hand_rig.json      the finger joints of the left hand (thumb .. pinky: three joints and a tip,
#                      plus the wrist, the forearm and the ring metacarpal), used to fit gloves.
#                      Measured here on the bare hand: a joint is the centre of the vertices two
#                      neighbouring finger bones share, the tip the end of the last segment.
#
# The same data is built here from P:\DZ into the user's library folder; nothing of it is part of
# this repository. Runs in a thread: no bpy.


import json
import math

from . import library


BODY_PARTS = (
    r"DZ\characters\heads\m_Adam.p3d",
    r"DZ\characters\tops\torso3_m.p3d",
    r"DZ\characters\pants\legs3_m.p3d",
    r"DZ\characters\shoes\feet3_m.p3d",
    r"DZ\characters\gloves\hands3_m.p3d",
)
HANDS = r"DZ\characters\gloves\hands3_m.p3d"

# The bones the clothing reference carries (DayzTemporarySkeleton without fingers, face and props)
BODY_BONES = (
    'pelvis', 'spine', 'spine1', 'spine2', 'spine3', 'neck', 'neck1', 'head',
    'leftshoulder', 'leftarm', 'leftarmextra', 'leftarmroll', 'leftelbowextra', 'leftforearm', 'leftforearmextra',
    'leftforearmroll', 'leftwristextra', 'lefthand',
    'rightshoulder', 'rightarm', 'rightarmextra', 'rightarmroll', 'rightelbowextra', 'rightforearm', 'rightforearmextra',
    'rightforearmroll', 'rightwristextra', 'righthand',
    'lefthipextra', 'leftupleg', 'leftuplegroll', 'leftkneeextra', 'leftleg', 'leftlegroll', 'leftfoot', 'lefttoebase',
    'righthipextra', 'rightupleg', 'rightuplegroll', 'rightkneeextra', 'rightleg', 'rightlegroll', 'rightfoot', 'righttoebase',
)

REFERENCE_FILE = "clothing_reference.p3d"
HAND_RIG_FILE = "hand_rig.json"


def _first_visual(model, name):
    from .p3d import lod_type
    lods = [lod for lod in model.lods if lod_type(lod.resolution) == 'RESOLUTION']
    if not lods:
        raise RuntimeError("%s has no visual LOD" % name)
    return min(lods, key=lambda lod: lod.resolution)


def merge_body(lods):
    """One fit.p3d LOD out of the body part LODs, with the BODY_BONES selections only."""

    from . import p3d as P

    points, flags, normals, faces = [], [], [], []
    uvs = []
    selections = {name: (bytearray(), bytearray()) for name in BODY_BONES}
    for lod in lods:
        point_base = len(points)
        normal_base = len(normals)
        points.extend(lod.points)
        flags.extend(list(lod.point_flags) or [0] * len(lod.points))
        normals.extend(lod.normals)
        loop_uvs = lod.uv_sets.get(0) if lod.uv_sets else None
        offset = 0
        for face in lod.faces:
            count = len(face.vertices)
            faces.append(P.Face([index + point_base for index in face.vertices], [index + normal_base for index in face.normal_indices],
                                list(face.uvs), face.flags, face.texture, face.material))
            if loop_uvs is not None and len(loop_uvs) >= offset + count:
                uvs.extend(loop_uvs[offset:offset + count])
            else:
                uvs.extend(face.uvs or [(0.0, 0.0)] * count)
            offset += count

        named = {selection.name.lower(): selection for selection in lod.selections}
        for name, (point_bytes, face_bytes) in selections.items():
            selection = named.get(name)
            if selection is not None:
                point_bytes.extend(bytes(selection.point_weights)[:len(lod.points)].ljust(len(lod.points), b"\0"))
                face_bytes.extend(bytes(selection.face_selected)[:len(lod.faces)].ljust(len(lod.faces), b"\0"))
            else:
                point_bytes.extend(bytes(len(lod.points)))
                face_bytes.extend(bytes(len(lod.faces)))

    merged = P.LOD(0.0, points, flags, normals, faces, uv_sets={0: uvs})
    merged.selections = [P.Selection(name, bytes(point_bytes), bytes(face_bytes))
                         for name, (point_bytes, face_bytes) in selections.items() if any(point_bytes)]
    return merged


# ------------------------------------------------------------------------------------- hand rig

def _weight(byte):
    if byte == 0:
        return 0.0
    if byte == 1:
        return 1.0
    return max(0.0, 1.0 - (byte - 1) / 255.0)


def _to_blender(point):
    return (point[0], point[2], point[1])


def _mean(points):
    count = len(points)
    return tuple(sum(point[axis] for point in points) / count for axis in range(3)) if count else None


def _sub(a, b):
    return tuple(a[i] - b[i] for i in range(3))


def _add(a, b, k=1.0):
    return tuple(a[i] + b[i] * k for i in range(3))


def _unit(v):
    length = math.sqrt(sum(c * c for c in v)) or 1.0
    return tuple(c / length for c in v)


def _dot(a, b):
    return sum(a[i] * b[i] for i in range(3))


def hand_rig(lod):
    """Left hand joints in Blender space (x left, -y forward, z up), the layout of DMT's hand_rig.json."""

    points = [_to_blender(point) for point in lod.points]
    weights = {selection.name.lower(): [_weight(byte) for byte in selection.point_weights] for selection in lod.selections}

    def members(name, minimum=0.0):
        values = weights.get(name)
        if values is None:
            raise RuntimeError("the hand model has no selection %s" % name)
        return [i for i, w in enumerate(values) if w > minimum]

    def centroid(name):
        values = weights[name]
        total = sum(values)
        if total <= 0:
            raise RuntimeError("the selection %s is empty" % name)
        return tuple(sum(points[i][axis] * w for i, w in enumerate(values)) / total for axis in range(3))

    def shared(a, b):
        both = set(members(a)) & set(members(b))
        if both:
            return _mean([points[i] for i in both])
        # No shared vertices: the middle between the closest vertices of both bones
        pa = [points[i] for i in members(a, 0.5)]
        pb = [points[i] for i in members(b, 0.5)]
        best = min(((p, q) for p in pa for q in pb), key=lambda pair: _dot(_sub(pair[0], pair[1]), _sub(pair[0], pair[1])))
        return _mean(best)

    rig = {}
    for finger in ('thumb', 'index', 'middle', 'ring', 'pinky'):
        parent = 'lefthandring' if finger in ('ring', 'pinky') else 'lefthand'
        bones = [parent] + ['lefthand%s%d' % (finger, i) for i in (1, 2, 3)]
        joints = [shared(a, b) for a, b in zip(bones, bones[1:])]
        last = members(bones[-1], 0.5)
        direction = _unit(_sub(_mean([points[i] for i in last]), joints[-1]))
        reach = max(_dot(_sub(points[i], joints[-1]), direction) for i in last)
        joints.append(_add(joints[-1], direction, reach * 0.85))
        rig[finger] = [[round(c, 4) for c in joint] for joint in joints]

    rig['wrist'] = [round(c, 4) for c in shared('leftforearmroll', 'lefthand')]
    rig['ring_meta'] = [round(c, 4) for c in centroid('lefthandring')]
    rig['forearm'] = [round(c, 4) for c in centroid('leftforearmroll')]
    return rig


@library.builder("clothing_reference", "Clothing reference body",
                 "The vanilla male body (head, torso, legs, feet, hands) with its skin weights, and the joints "
                 "of the hand: what clothing is fitted onto and takes its weights from",
                 [REFERENCE_FILE, HAND_RIG_FILE], order=60)
def build_clothing_reference(ctx):
    from . import p3d as P

    lods = []
    hands = None
    for game_path in BODY_PARTS:
        model = ctx.read_p3d(game_path)
        lod = _first_visual(model, game_path)
        lods.append(lod)
        if game_path == HANDS:
            hands = lod
        ctx.log("  %s: %d points, %d faces" % (game_path.split("\\")[-1], len(lod.points), len(lod.faces)))

    body = merge_body(lods)
    missing = [name for name in BODY_BONES if name not in {selection.name for selection in body.selections}]
    if missing:
        raise RuntimeError("the body parts have no weights for: " + ", ".join(missing))

    P.write_p3d(P.P3D([body]), ctx.path(REFERENCE_FILE))
    library.save_json(HAND_RIG_FILE, hand_rig(hands))
    ctx.log("  reference body: %d points, %d faces, %d bones" % (len(body.points), len(body.faces), len(body.selections)))
