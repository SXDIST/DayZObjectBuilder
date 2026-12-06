# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""A downloaded building into DayZ the way the vanilla houses are made (House_1W01, House_2W01): the visual LOD,
Geometry from boxes, Roadway (floors, stair ramps), View and Fire Geometry with penetration materials,
doors with a hinge and an animation, Memory, model.cfg and config.cpp.

Vanilla buildings make Geometry from simple boxes (a wall is a box), each door is its own component
doorsN, Roadway is made of faces with a surface texture and stairs are one sloped ramp. Here the model
is turned into voxels (10 cm), the voxels are merged into boxes, and the top faces of the boxes with
room for a person above them become Roadway. P3D coordinates: x, y up, z (Blender x, z, y)."""

import math
import os
import re
import tempfile

import bmesh
import bpy
import numpy as np

from . import host
from . import weapon_fit as WF
from . import vehicle_fit as VF

# The model is never decimated (the users asked for it): only the full LOD; above the binarize
# vertex limit it is split, not simplified (host.export_p3d_objects does that)
LOD_RATIOS = ((1.0, 1.0),)
DOOR_WORDS = ('door', 'dver', 'dveř', 'tür', 'tuer', 'porte', 'puerta', 'porta', 'двер', 'gate', 'vrata')
GLASS_WORDS = ('glass', 'sklo', 'window', 'okno', 'fenster', 'vitre', 'стекл', 'окно')
CLEARANCE = 1.8  # free height above a floor for it to be walkable (m)

# Words in the material name -> vanilla Roadway surface (dz\surfaces\data\roadway\<name>.paa)
ROAD = {'wood': 'wood_parquet_int', 'parquet': 'wood_parquet_int', 'floor': 'wood_parquet_int', 'carpet': 'textile_carpet_int',
        'tile': 'ceramic_tiles_roof_ext', 'roof': 'ceramic_tiles_roof_ext', 'stone': 'stone_ext', 'metal': 'metal_thin_ext', 'iron': 'metal_thin_ext'}
# Words in the material name -> vanilla penetration material (dz\data\data\penetration\<name>.rvmat)
FIRE = {'wood': 'wood', 'plank': 'wood', 'door': 'wood', 'brick': 'bricks', 'metal': 'metalplate', 'iron': 'iron', 'steel': 'iron',
        'glass': 'glass_house', 'cloth': 'cloth', 'fabric': 'cloth'}
ROADWAY_TEXTURE = "dz\\surfaces\\data\\roadway\\%s.paa"
PENETRATION_RVMAT = "dz\\data\\data\\penetration\\%s.rvmat"


def _np_bl(P): return np.stack((P[:, 0], P[:, 2], P[:, 1]), axis=1)


def _word(name, words):
    n = (name or '').lower()
    return any(w in n for w in words)


def _mesh_obj(name, verts, faces, collection):
    return WF._mesh_obj(name, verts, faces, collection)


def _add_group(obj, name, vertex_ids):
    group = obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
    if len(vertex_ids):
        group.add([int(i) for i in vertex_ids], 1.0, 'REPLACE')


def _memory_lod(name, collection, points):
    """Memory LOD from {selection: [P3D points]}."""

    verts = []
    groups = []
    for key, pts in points.items():
        ids = []
        for p in pts:
            ids.append(len(verts))
            verts.append((p[0], p[2], p[1]))
        groups.append((key, ids))
    obj = _mesh_obj(name, verts, [], collection)
    for key, ids in groups:
        _add_group(obj, key, ids)
    host.set_lod(obj, 'MEMORY', 1.0e15, (('autocenter', '0'),))
    return obj


# ---------------------------------------------------------------- source
def pick_building(objects, source, log):
    """A file can hold several buildings side by side (variants, an intact and a ruined version). The objects are
    grouped by what touches or overlaps (gaps up to 2 % of the scene size); the group of the chosen model is used,
    and when only a small piece is chosen (a lamp, rubble), the largest group. Otherwise Geometry, Roadway and the
    centre would span all of them."""
    import mathutils
    objs = [o for o in objects if o.type == 'MESH' and len(o.data.polygons)]
    if len(objs) < 2:
        return objects
    box = []
    for o in objs:
        C = np.array([tuple(o.matrix_world @ mathutils.Vector(c)) for c in o.bound_box])
        box.append((C.min(0), C.max(0)))
    lo = np.min([b[0] for b in box], axis=0)
    hi = np.max([b[1] for b in box], axis=0)
    gap = 0.02 * float(np.linalg.norm(hi - lo))
    groups = {k: g for k, g in enumerate(_touching(box, gap))}
    if len(groups) < 2:
        return objects
    find = lambda i: next(k for k, g in groups.items() if i in g)
    faces = {g: sum(len(objs[i].data.polygons) for i in ids) for g, ids in groups.items()}
    best = max(faces, key=faces.get)
    if source in objs:
        g = find(objs.index(source))
        if faces[g] >= 0.2 * faces[best]:
            best = g
    keep = [objs[i] for i in groups[best]]
    log['ignored_objects'] = [o.name for o in objs if o not in keep]
    log['buildings_in_file'] = len(groups)
    return keep


def face_info(objects, me):
    """Object name of every face: faces come in the order of the objects, n-gons are split into triangles."""
    names = []
    counts = []
    for obj in objects:
        if obj.type != 'MESH':
            continue
        n = 0
        for p in obj.data.polygons:
            n += 1 if len(p.vertices) <= 4 else len(p.vertices) - 2
        counts.append((obj.name, n))
    if sum(c for _n, c in counts) != len(me.polygons):
        # fallback: by material
        return [''] * len(me.polygons)
    for name, c in counts:
        names += [name] * c
    return names


def orient(P, me, log):
    """Metres, walls along the axes (the most common direction of the upright faces), ground at y=0, centre of the
    footprint at the origin."""
    ext = np.ptp(P, axis=0)
    scale = 1.0
    if ext.max() > 2000:
        scale = 0.001
    elif ext.max() > 150:
        scale = 0.01
    P = P * scale
    ang = []
    w = []
    for p in me.polygons:
        n = np.array((p.normal.x, p.normal.y, p.normal.z))  # Blender
        if abs(n[2]) < 0.3 and p.area > 0:
            ang.append(math.atan2(n[1], n[0]) % (math.pi / 2))
            w.append(p.area * scale * scale)
    rot = 0.0
    if ang:
        h, edges = np.histogram(ang, bins=90, range=(0, math.pi / 2), weights=w)
        i = int(np.argmax(h))
        rot = (edges[i] + edges[i + 1]) * 0.5
        # the centre of the 1 degree bin alone turned axis aligned buildings by half a degree: refine it with
        # the weighted mean of the angles around the peak (the angles repeat every 90 degrees)
        a = np.array(ang)
        d = np.mod(a - rot + math.pi / 4, math.pi / 2) - math.pi / 4
        near = np.abs(d) <= (edges[1] - edges[0]) * 1.5
        if near.any():
            rot = float(rot + np.average(d[near], weights=np.array(w)[near]))
        rot = rot % (math.pi / 2)
        if rot > math.pi / 4:
            rot -= math.pi / 2
    c, s = math.cos(-rot), math.sin(-rot)
    # P3D: x, y up, z; rotation around y
    X = P[:, 0] * c - P[:, 2] * s
    Z = P[:, 0] * s + P[:, 2] * c
    P = np.stack((X, P[:, 1], Z), axis=1)
    lo = P.min(0)
    hi = P.max(0)
    move = np.array((-(lo[0] + hi[0]) * 0.5, -lo[1], -(lo[2] + hi[2]) * 0.5))
    P = P + move
    log['pose'] = {'scale': scale, 'rotation_deg': round(math.degrees(rot), 2), 'size': np.round(hi - lo, 2).tolist()}
    # the same transform in Blender axes (source -> output); its inverse puts the finished LODs back over the source
    log['_to_output'] = [[scale * c, -scale * s, 0.0, float(move[0])], [scale * s, scale * c, 0.0, float(move[2])],
                         [0.0, 0.0, scale, float(move[1])], [0.0, 0.0, 0.0, 1.0]]
    return P


# ---------------------------------------------------------------- parts
DOOR_TOKEN = re.compile(r'(door|doors|dver[eií]?|dveř[eí]?|dvířka|tür|tuer|türe|porte|puerta|porta|двер\w*|gate|vrata|branka)$')
NOT_DOOR = ('frame', 'jamb', 'zarub', 'zárub', 'trim', 'casing', 'rahmen', 'cadre', 'marco', 'рам', 'lintel', 'sill', 'prah', 'threshold', 'bell', 'sign')
NOT_DOOR_TOKENS = ('outdoor', 'indoor', 'outdoors', 'indoors')


def _tokens(name):
    s = re.sub(r'([a-z])([A-Z])', r'\1 \2', name or '')
    return [t for t in re.split(r'[^0-9a-zA-ZÀ-ɏЀ-ӿ]+', s.lower()) if t]


def door_name(name):
    """A door name is a whole word (Door, door_01, DoorLeft, dvere), not Outdoor_Wall, Indoor, DoorFrame or a jamb."""
    toks = _tokens(name)
    if any(t in NOT_DOOR_TOKENS for t in toks):
        toks = [t for t in toks if t not in NOT_DOOR_TOKENS]
    hit = [re.sub(r'\d+$', '', t) for t in toks]
    if not any(DOOR_TOKEN.match(t) for t in hit if t):
        return False
    return not any(any(w in t for w in NOT_DOOR) for t in toks if not DOOR_TOKEN.match(re.sub(r'\d+$', '', t)))


def _face_objects(me, fallback):
    names = list(me.get('dmt_obj_names', []))
    attr = me.attributes.get('dmt_obj')
    if not names or attr is None or attr.domain != 'FACE':
        return fallback
    idx = np.zeros(len(me.polygons), np.int64)
    attr.data.foreach_get('value', idx)
    return [names[i] if i < len(names) else '' for i in idx]


def _face_groups(me, faces):
    """Connected pieces made of the given faces only (a door welded to the wall comes apart from the wall)."""
    parent = {f: f for f in faces}
    by_vertex = {}

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for f in faces:
        for v in me.polygons[f].vertices:
            g = by_vertex.setdefault(v, f)
            if g != f:
                parent[find(f)] = find(g)
    out = {}
    for f in faces:
        out.setdefault(find(f), []).append(f)
    return list(out.values())


def _touching(boxes, gap):
    """Groups of boxes (lo, hi) that touch each other (gaps up to gap)."""
    n = len(boxes)
    parent = list(range(n))
    if not n:
        return []
    L = np.array([b[0] for b in boxes], float)
    H = np.array([b[1] for b in boxes], float)

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for i in range(n - 1):
        hit = np.nonzero(np.all(L[i] - gap <= H[i + 1:], axis=1) & np.all(L[i + 1:] - gap <= H[i], axis=1))[0] + i + 1
        for j in hit:
            parent[find(i)] = find(int(j))
    out = {}
    for i in range(n):
        out.setdefault(find(i), []).append(i)
    return list(out.values())


def _leaf_shape(lo, hi, max_thick=0.2):
    s = hi - lo
    w = max(s[0], s[2])
    t = min(s[0], s[2])
    return 1.6 < s[1] < 2.8 and 0.5 < w < 2.0 and t < max_thick


DOOR_ATTR = 'dmt_door'


def door_marks(me):
    """Doors marked by hand for every face: the face attribute dmt_door (faces selected in Edit Mode) or the object
    property dmt_door (selected objects). 1 = door, -1 = not a door, 0 = the plugin decides."""
    mark = np.zeros(len(me.polygons), np.int64)
    attr = me.attributes.get(DOOR_ATTR)
    if attr is not None and attr.domain == 'FACE' and attr.data_type == 'INT':
        attr.data.foreach_get('value', mark)
    names = list(me.get('dmt_obj_names', []))
    oa = me.attributes.get('dmt_obj')
    if names and oa is not None:
        idx = np.zeros(len(me.polygons), np.int64)
        oa.data.foreach_get('value', idx)
        val = np.array([int(bpy.data.objects[n].get(DOOR_ATTR, 0)) if bpy.data.objects.get(n) else 0 for n in names] + [0])
        om = val[np.clip(idx, 0, len(names))]
        mark = np.where(mark == 0, om, mark)
    return mark


def classify(P, me, face_obj, log):
    """Faces: 'door<N>', 'glass' or 'static'.
    1) The object or material name is a door word (not Outdoor, DoorFrame, jambs). Only those faces are doors, not the
       whole connected piece of mesh (a door welded to the wall); pieces that touch make one leaf; an object with
       several leaves (double doors, every door in one object) is split into leaves; handles and hinges join the
       nearest leaf.
    2) Other thin upright panels of door size (also made of planks), only when there are no names, or a wardrobe
       would be taken.
    3) Glass inside a leaf turns with the door."""
    face_obj = _face_objects(me, face_obj)
    label = WF._parts(me)
    mats = [(m.name if m else '') for m in me.materials]
    n = label.max() + 1
    lo = np.full((n, 3), np.inf)
    hi = np.full((n, 3), -np.inf)
    np.minimum.at(lo, label, P)
    np.maximum.at(hi, label, P)
    face_comp = np.array([label[p.vertices[0]] for p in me.polygons])
    kind = ['static'] * len(me.polygons)
    named = []
    is_glass = np.zeros(len(me.polygons), bool)
    mark = door_marks(me)  # marked by hand: 1 door, -1 not a door
    forced = bool((mark > 0).any())
    for i, p in enumerate(me.polygons):
        m = mats[p.material_index] if p.material_index < len(mats) else ''
        if mark[i] > 0:
            named.append(i)
            continue
        if _word(m, GLASS_WORDS) or _word(face_obj[i], GLASS_WORDS):
            kind[i] = 'glass'
            is_glass[i] = True
            continue
        if not forced and mark[i] == 0 and (door_name(face_obj[i]) or door_name(m)):
            named.append(i)
    log['doors_marked'] = forced

    def fbox(fs):
        ids = sorted({v for f in fs for v in me.polygons[f].vertices})
        Q = P[ids]
        return Q.min(0), Q.max(0)

    leaves = []  # lists of faces
    if named:
        pieces = _face_groups(me, named)
        boxes = [fbox(fs) for fs in pieces]
        clusters = _touching(boxes, 0.02)
        big = []
        small = []
        for cl in clusters:
            fs = [f for i in cl for f in pieces[i]]
            a, b = fbox(fs)
            s = b - a
            if (max(s) < 0.3 if forced else s[1] < 1.2):  # marked by hand: everything but tiny pieces is a door
                small.append(fs)
                continue
            if max(s[0], s[2]) > 2.0 and not forced:
                # several leaves that touch (double doors): every tall piece is a leaf
                tall = [i for i in cl if (boxes[i][1] - boxes[i][0])[1] >= 1.2]
                if len(tall) > 1:
                    for i in tall:
                        big.append(list(pieces[i]))
                    small += [pieces[i] for i in cl if i not in tall]
                    continue
            if forced or (s[1] < 3.2 and max(s[0], s[2]) < 2.6):  # a larger piece (a "Door" atlas also on walls) is no door
                big.append(fs)
        for fs in small:
            if not big:
                break
            a, b = fbox(fs)
            c = (a + b) * 0.5
            d = [np.linalg.norm(np.maximum(0, np.maximum(fbox(L)[0] - c, c - fbox(L)[1]))) for L in big]
            k = int(np.argmin(d))
            if d[k] < 0.3:
                big[k] += fs  # handle, hinge; distant small pieces (cupboard doors) stay static
        leaves = big
    if not leaves and not forced:
        # by shape: separate thin upright panels; panels made of planks are joined first
        comps = [c for c in range(n) if np.isfinite(lo[c, 0])]
        thin = [c for c in comps if min((hi[c] - lo[c])[0], (hi[c] - lo[c])[2]) < 0.2 and (hi[c] - lo[c])[1] < 2.8 and max((hi[c] - lo[c])[0], (hi[c] - lo[c])[2]) < 2.0]
        faces_of = {}
        banned = {int(face_comp[i]) for i in np.nonzero(mark < 0)[0]}
        thin = [c for c in thin if int(c) not in banned]
        groups = _touching([(lo[c], hi[c]) for c in thin], 0.01)
        for i, c in enumerate(face_comp):
            if not is_glass[i]:
                faces_of.setdefault(int(c), []).append(i)
        for g in groups:
            cs = [thin[i] for i in g]
            a = np.min([lo[c] for c in cs], axis=0)
            b = np.max([hi[c] for c in cs], axis=0)
            if _leaf_shape(a, b):
                leaves.append([f for c in cs for f in faces_of.get(int(c), [])])
    for k, fs in enumerate(leaves):
        for f in fs:
            kind[f] = 'door%d' % (k + 1)
    # glass inside a leaf (a window in the door) turns with it
    if leaves and is_glass.any():
        lb = [fbox(fs) for fs in leaves]
        for fs in _face_groups(me, [i for i in range(len(kind)) if kind[i] == 'glass']):
            a, b = fbox(fs)
            for k, (la, lb_) in enumerate(lb):
                if np.all(a >= la - 0.03) and np.all(b <= lb_ + 0.03):
                    for f in fs:
                        kind[f] = 'door%d' % (k + 1)
                    break
    log['doors'] = len(leaves)
    log['glass_faces'] = kind.count('glass')
    # nearly the whole building marked by hand as a door = a wrong selection
    log['door_share'] = round(sum(1 for k in kind if k.startswith('door')) / max(len(kind), 1), 3)
    return kind, face_comp


# ---------------------------------------------------------------- voxels and boxes
def _fill_gaps(grid, gap_max=3):
    """Voxels between two occupied ones up to gap_max voxels apart along each axis (a wall of two faces is solid)."""
    for axis in (0, 2, 1):
        g = np.moveaxis(grid, axis, -1).copy()
        n = g.shape[-1]
        for gap in range(1, gap_max + 1):
            if gap + 1 >= n:
                break
            cand = np.zeros_like(g)
            for d in range(1, gap + 1):
                left = np.zeros_like(g)
                left[..., d:] = g[..., :-d]
                right = np.zeros_like(g)
                right[..., :-(gap + 1 - d)] = g[..., gap + 1 - d:]
                cand |= left & right
            g |= cand
        grid = np.moveaxis(g, -1, axis)
    return grid


def voxelize(P, faces, h, groups=None):
    """Occupied voxels from the faces (points every h/2). Gaps are filled only within one piece of mesh: a wall is
    solid, the shards of a window or a railing stay apart."""
    lo = P.min(0) - h
    hi = P.max(0) + h
    dims = np.ceil((hi - lo) / h).astype(int) + 1
    grid = np.zeros(dims, bool)
    groups = groups if groups is not None else [0] * len(faces)
    by = {}
    for f, g in zip(faces, groups):
        by.setdefault(g, []).append(f)
    for fs in by.values():
        pts = []
        for f in fs:
            T = P[f]
            for a, b, c in ([T[0], T[1], T[2]],) if len(T) == 3 else ([T[0], T[1], T[2]], [T[0], T[2], T[3]]):
                L = max(np.linalg.norm(b - a), np.linalg.norm(c - a), np.linalg.norm(c - b))
                k = max(1, int(math.ceil(L / (h * 0.5))))
                u, v = np.meshgrid(np.arange(k + 1), np.arange(k + 1))
                m = (u + v) <= k
                u = u[m] / k
                v = v[m] / k
                pts.append(a + np.outer(u, b - a) + np.outer(v, c - a))
        idx = np.floor((np.vstack(pts) - lo) / h).astype(int)
        i0 = idx.min(0)
        i1 = idx.max(0) + 1
        local = np.zeros(i1 - i0, bool)
        q = idx - i0
        local[q[:, 0], q[:, 1], q[:, 2]] = True
        local = _fill_gaps(local)
        grid[i0[0]:i1[0], i0[1]:i1[1], i0[2]:i1[2]] |= local
    return grid, lo


def greedy_boxes(grid):
    """Connected occupied regions as boxes (greedy along x, z, y); returns [(i0, j0, k0, i1, j1, k1)] inclusive."""
    g = grid.copy()
    X, Y, Z = g.shape
    boxes = []
    occ = np.argwhere(g)
    order = np.lexsort((occ[:, 0], occ[:, 2], occ[:, 1]))
    for i, j, k in occ[order]:
        if not g[i, j, k]:
            continue
        i1 = i
        while i1 + 1 < X and g[i1 + 1, j, k]:
            i1 += 1
        k1 = k
        while k1 + 1 < Z and g[i:i1 + 1, j, k1 + 1].all():
            k1 += 1
        j1 = j
        while j1 + 1 < Y and g[i:i1 + 1, j1 + 1, k:k1 + 1].all():
            j1 += 1
        g[i:i1 + 1, j:j1 + 1, k:k1 + 1] = False
        boxes.append((i, j, k, i1, j1, k1))
    return boxes


def _box_pts(lo, hi):
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    return [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]


def _box_faces(base):
    q = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    # P3D -> Blender swaps the axes (a mirror): the order is reversed so the normals point out;
    # triangles as in vanilla (12 faces per box)
    out = []
    for f in q:
        r = [base + i for i in reversed(f)]
        out += [[r[0], r[1], r[2]], [r[0], r[2], r[3]]]
    return out


def boxes_lod(name, collection, boxes, lod_type, resolution, props=(), mass_total=None, mats=None, extra=()):
    """Boxes as componentNN; extra = [(lo, hi, [selections], rvmat)] (doors, glass)."""
    from . import materials

    verts = []
    faces = []
    groups = {}
    face_mat = []
    mat_names = []
    k = 0
    for item in list(boxes) + list(extra):
        lo, hi, names, rvmat = item if len(item) == 4 else (item[0], item[1], (), None)
        k += 1
        base = len(verts)
        verts += [(p[0], p[2], p[1]) for p in _box_pts(lo, hi)]
        fs = _box_faces(base)
        faces += fs
        for g in ['Component%02d' % k] + list(names):
            groups.setdefault(g, []).extend(range(base, base + 8))
        if rvmat not in mat_names:
            mat_names.append(rvmat)
        face_mat += [mat_names.index(rvmat)] * len(fs)
    obj = _mesh_obj(name, verts, faces, collection)
    for g, ids in groups.items():
        _add_group(obj, g, ids)
    if any(mat_names):
        for r in mat_names:
            obj.data.materials.append(materials.unique_material('', r or ''))
        for p, mi in zip(obj.data.polygons, face_mat):
            p.material_index = mi
    if mass_total is not None and verts:
        vol = []
        for item in list(boxes) + list(extra):
            lo, hi = item[0], item[1]
            vol += [max(np.prod(np.array(hi) - np.array(lo)), 1e-4) / 8.0] * 8
        vol = np.array(vol)
        vol = vol / vol.sum() * mass_total
        attr = obj.data.attributes.new('a3ob_mass', 'FLOAT', 'POINT')
        attr.data.foreach_set('value', [float(v) for v in vol])
    host.set_lod(obj, lod_type, resolution, props)
    return obj


# ---------------------------------------------------------------- Roadway
def roadway(grid, lo, h, surface_of):
    """Top faces of occupied voxels with free room above them; stairs (a run of small steps) as a ramp."""
    X, Y, Z = grid.shape
    need = int(math.ceil(CLEARANCE / h))
    top = grid.copy()
    top[:, :-1, :] &= ~grid[:, 1:, :]
    free = np.zeros_like(grid)
    for j in range(Y):
        hi = min(Y, j + 1 + need)
        free[:, j, :] = ~grid[:, j + 1:hi, :].any(1) if j + 1 < Y else True
    walk = top & free
    rects = []
    for j in range(Y):
        layer = walk[:, j, :].copy()
        if not layer.any():
            continue
        for i, k in np.argwhere(layer):
            if not layer[i, k]:
                continue
            i1 = i
            while i1 + 1 < X and layer[i1 + 1, k]:
                i1 += 1
            k1 = k
            while k1 + 1 < Z and layer[i:i1 + 1, k1 + 1].all():
                k1 += 1
            layer[i:i1 + 1, k:k1 + 1] = False
            y = lo[1] + (j + 1) * h
            rects.append([lo[0] + i * h, y, lo[2] + k * h, lo[0] + (i1 + 1) * h, lo[2] + (k1 + 1) * h])
    rects = [r for r in rects if (r[3] - r[0]) * (r[4] - r[2]) >= 0.04]
    ramps, used = _stairs(rects, h)
    quads = []
    for n, r in enumerate(rects):
        if n in used:
            continue
        x0, y, z0, x1, z1 = r
        c = ((x0 + x1) * 0.5, y, (z0 + z1) * 0.5)
        quads.append(([(x0, y, z0), (x1, y, z0), (x1, y, z1), (x0, y, z1)], surface_of(c)))
    for q in ramps:
        quads.append((q, 'concrete_stairs_int'))
    return quads


def _stairs(rects, h):
    """A chain of small areas, each next one 10-35 cm higher and right beside it: a ramp from the lowest to the
    highest step."""
    small = [i for i, r in enumerate(rects) if (r[3] - r[0]) * (r[4] - r[2]) < 2.5]

    def touch(a, b):
        return not (a[3] < b[0] - h * 1.5 or b[3] < a[0] - h * 1.5 or a[4] < b[2] - h * 1.5 or b[4] < a[2] - h * 1.5)

    nxt = {}
    for i in small:
        for j in small:
            d = rects[j][1] - rects[i][1]
            if 0.08 < d < 0.36 and touch(rects[i], rects[j]):
                nxt.setdefault(i, []).append(j)
    ramps = []
    used = set()
    starts = [i for i in small if i in nxt and not any(i in v for v in nxt.values())]
    for s in starts:
        chain = [s]
        while chain[-1] in nxt:
            cand = [j for j in nxt[chain[-1]] if j not in chain]
            if not cand:
                break
            chain.append(min(cand, key=lambda j: rects[j][1]))
        if len(chain) < 3:
            continue
        a = rects[chain[0]]
        b = rects[chain[-1]]
        ca = np.array(((a[0] + a[3]) * 0.5, (a[2] + a[4]) * 0.5))
        cb = np.array(((b[0] + b[3]) * 0.5, (b[2] + b[4]) * 0.5))
        d = cb - ca
        if abs(d[0]) >= abs(d[1]):
            sgn = 1 if d[0] > 0 else -1
            za = min(r[2] for r in (rects[i] for i in chain))
            zb = max(r[4] for r in (rects[i] for i in chain))
            xs = a[0] if sgn > 0 else a[3]
            xe = b[3] if sgn > 0 else b[0]
            ya = a[1] - (rects[chain[1]][1] - a[1])
            yb = b[1]
            q = [(xs, ya, za), (xe, yb, za), (xe, yb, zb), (xs, ya, zb)]
        else:
            sgn = 1 if d[1] > 0 else -1
            xa = min(r[0] for r in (rects[i] for i in chain))
            xb = max(r[3] for r in (rects[i] for i in chain))
            zs = a[2] if sgn > 0 else a[4]
            ze = b[4] if sgn > 0 else b[2]
            ya = a[1] - (rects[chain[1]][1] - a[1])
            yb = b[1]
            q = [(xa, ya, zs), (xb, ya, zs), (xb, yb, ze), (xa, yb, ze)]
        ramps.append(q)
        used.update(chain)
    return ramps, used


def roadway_lod(name, collection, quads):
    from . import materials

    verts = []
    faces = []
    mat_ids = []
    names = []
    for q, surf in quads:
        b = len(verts)
        verts += [(p[0], p[2], p[1]) for p in q]
        # the face points up (P3D y); swapping the axes reverses the order
        faces.append([b + 3, b + 2, b + 1, b])
        tex = ROADWAY_TEXTURE % surf
        if tex not in names:
            names.append(tex)
        mat_ids.append(names.index(tex))
    obj = _mesh_obj(name, verts, faces, collection)
    for t in names:
        obj.data.materials.append(materials.unique_material(t, ''))
    for p, mi in zip(obj.data.polygons, mat_ids):
        p.material_index = mi
    # Roadway needs UVs (MLOD)
    layer = obj.data.uv_layers.new(name='UVMap')
    for p in obj.data.polygons:
        for li, uv in zip(p.loop_indices, ((0, 0), (1, 0), (1, 1), (0, 1))):
            layer.data[li].uv = uv
    host.set_lod(obj, 'ROADWAY', 3.0e15)
    return obj


# ---------------------------------------------------------------- main entry
def analyze_building(objects, log):
    """The common start of the check and the build: one mesh (world coordinates of the source), the P3D points,
    and the kind of every face."""
    objs = VF.source_objects(objects)
    if not objs:
        raise RuntimeError("No usable building model (only empty meshes, text or helper objects)")
    me = WF.gather(objs)
    face_obj = face_info(objs, me)
    removed = VF.clean_mesh(me, log)[1]
    if removed:
        face_obj = [''] * len(me.polygons)
    V = np.array([v.co for v in me.vertices])
    P = np.stack((V[:, 0], V[:, 2], V[:, 1]), axis=1)
    P = orient(P, me, log)
    kind, face_comp = classify(P, me, face_obj, log)
    return me, P, kind, face_comp


def build_building(context, objects, name, out_dir, game_prefix, slots, log, voxel=0.1):
    me, P, kind, face_comp = analyze_building(objects, log)
    mats = [(m.name.lower() if m else '') for m in me.materials]
    collection = bpy.data.collections.new('DZOB Building - %s' % name)
    context.scene.collection.children.link(collection)
    dmats = []
    for texture, rvmat in slots:
        m = bpy.data.materials.new('%s_mat' % name)
        host.set_material_paths(m, texture, rvmat)
        dmats.append(m)
    for p in me.polygons:
        p.material_index = min(p.material_index, len(dmats) - 1)
    # ---- visual LODs: doors as selections doorsN
    door_ids = sorted({k for k in kind if k.startswith('door')}, key=lambda s: int(s[4:]))
    names = [('doors' + k[4:]) if k.startswith('door') else 'body' for k in kind]
    parts = WF._split_mesh(me, _np_bl(P), names, ['body'] + ['doors' + d[4:] for d in door_ids])
    visual = []
    for resolution, _ratio in LOD_RATIOS:
        pieces = []
        for part, data in parts.items():
            obj = WF._mesh_obj('%s_LOD%g_%s' % (name, resolution, part), data['verts'], data['faces'], collection, data['uvs'], dmats, data['mat'])
            if part != 'body':
                _add_group(obj, part, range(len(obj.data.vertices)))
            pieces.append(obj)
        for o in pieces:
            o.select_set(True)
        context.view_layer.objects.active = pieces[0]
        with context.temp_override(active_object=pieces[0], selected_editable_objects=pieces, selected_objects=pieces):
            bpy.ops.object.join()
        obj = pieces[0]
        obj.name = '%s_LOD%g' % (name, resolution)
        host.set_lod(obj, 'RESOLUTION', resolution, [])
        visual.append(obj)
    # ---- voxels of the walls and the furniture (without doors and glass)
    static = [list(p.vertices) for i, p in enumerate(me.polygons) if kind[i] == 'static']
    sgroups = [int(face_comp[i]) for i, p in enumerate(me.polygons) if kind[i] == 'static']
    size = np.ptp(P, axis=0)
    h = voxel if size.max() < 40 else 0.2
    grid, lo = voxelize(P, static, h, sgroups)
    boxes = greedy_boxes(grid)
    if len(boxes) > 1500 and h < 0.2:
        h = 0.2
        grid, lo = voxelize(P, static, h, sgroups)
        boxes = greedy_boxes(grid)

    def box_world(b):
        return (lo + np.array(b[:3]) * h).tolist(), (lo + (np.array(b[3:]) + 1) * h).tolist()

    world = [box_world(b) for b in boxes]
    log['voxel'] = h
    log['boxes'] = len(world)
    # penetration material by the nearest face of the box
    centres = np.array([[(f[0][i] + f[1][i]) * 0.5 for i in range(3)] for f in world]) if world else np.zeros((0, 3))
    fc = np.array([P[list(p.vertices)].mean(0) for p in me.polygons])
    fm = [mats[p.material_index] if p.material_index < len(mats) else '' for p in me.polygons]
    from mathutils.kdtree import KDTree
    tree = KDTree(len(fc))
    for i, c in enumerate(fc):
        tree.insert(c.tolist(), i)
    tree.balance()

    def material_near(c):
        _co, i, _d = tree.find(list(c))
        return fm[i] if i is not None else ''

    def fire_rvmat(m):
        return PENETRATION_RVMAT % next((v for k, v in FIRE.items() if k in m), 'concrete')

    def surface(c):
        m = material_near(c)
        return next((v for k, v in ROAD.items() if k in m), 'concrete_ext')

    door_boxes = []
    for d in door_ids:
        ids = sorted({v for i, p in enumerate(me.polygons) if kind[i] == d for v in p.vertices})
        D = P[ids]
        door_boxes.append((D.min(0).tolist(), D.max(0).tolist(), ['doors' + d[4:]]))
    glass_boxes = []
    if 'glass' in kind:
        lab = WF._parts(me)
        comps = {}
        for i, p in enumerate(me.polygons):
            if kind[i] == 'glass':
                comps.setdefault(lab[p.vertices[0]], []).extend(p.vertices)
        for ids in comps.values():
            Q = P[sorted(set(ids))]
            a = Q.min(0)
            b = Q.max(0)
            t = np.where((b - a) < 0.04, 0.02, 0.0)
            glass_boxes.append(((a - t).tolist(), (b + t).tolist()))
    geo_props = (('map', 'house'), ('damage', 'no'), ('class', 'house'), ('autocenter', '0'))
    # steps, thresholds and low slabs: people walk over them on the Roadway, in the collision they would stop them
    # (vanilla has none there)
    walkable = [w for w in world if not ((w[1][1] - w[0][1]) <= 0.45 and min(w[1][0] - w[0][0], w[1][2] - w[0][2]) >= 0.2)]
    log['geometry_boxes'] = len(walkable)
    special = [boxes_lod('%s_Geometry' % name, collection, walkable, 'GEOMETRY', 1.0e13, geo_props, mass_total=50000.0,
                         extra=[(a, b, n, None) for a, b, n in door_boxes])]
    special.append(boxes_lod('%s_ViewGeometry' % name, collection, world, 'VIEW_GEOMETRY', 6.0e15, extra=[(a, b, n, None) for a, b, n in door_boxes]))
    fire = [(a, b, (), fire_rvmat(material_near(c))) for (a, b), c in zip(world, centres)]
    fire += [(a, b, n, PENETRATION_RVMAT % 'wood') for a, b, n in door_boxes]
    fire += [(a, b, (), PENETRATION_RVMAT % 'glass_house') for a, b in glass_boxes]
    special.append(boxes_lod('%s_FireGeometry' % name, collection, [], 'FIRE_GEOMETRY', 7.0e15, extra=fire))
    quads = roadway(grid, lo, h, surface)
    log['roadway'] = len(quads)
    special.append(roadway_lod('%s_Roadway' % name, collection, quads))
    memory, doors = _door_memory(P, me, kind, door_ids)
    lo_all = P.min(0)
    hi_all = P.max(0)
    special.append(_memory_lod('%s_Memory' % name, collection, memory))
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, name + '.p3d')
    host.export_p3d_objects(context.scene, visual + special, path, 'CUSTOM')
    collection['dmt_p3d'] = path
    # The P3D is saved centred (centre of the footprint at the origin, walls along the axes: what DayZ wants);
    # in Blender the finished LODs go back over the source, or Geometry would stand beside a moved or turned building
    import mathutils
    back = mathutils.Matrix(log['_to_output']).inverted_safe()
    for o in visual + special:
        o.matrix_world = back @ o.matrix_world
    # all LODs lie over each other: the coarse boxes of Geometry would stick out of the detailed model and look like
    # something that is not in it. The visual LOD stays visible, the others can be shown in the Outliner.
    for o in visual[1:] + special:
        try:
            o.hide_set(True)
        except Exception:
            pass
    collection['dmt_centered_export'] = "The P3D is centred; in Blender the LODs are moved back over the source"
    bpy.data.meshes.remove(me)
    return {'building': path}, {'doors': doors, 'size': (hi_all - lo_all).tolist()}


def _door_memory(P, me, kind, door_ids):
    """The hinge on the upright edge of the door; the action point in the middle of the door at handle height."""
    mem = {}
    doors = []
    centre = P.mean(0)
    for d in door_ids:
        n = d[4:]
        ids = sorted({v for i, p in enumerate(me.polygons) if kind[i] == d for v in p.vertices})
        D = P[ids]
        lo = D.min(0)
        hi = D.max(0)
        s = hi - lo
        along = 0 if s[0] >= s[2] else 2
        across = 2 - along
        mid = (lo + hi) * 0.5
        # hinge: without more information the left edge
        e0 = lo.copy()
        e0[across] = mid[across]
        e1 = e0.copy()
        e1[along] = hi[along]
        hinge = e0
        axis = [[hinge[0], lo[1], hinge[2]], [hinge[0], hi[1], hinge[2]]]
        # opening inwards: try +90 and -90 degrees, take what moves the free edge towards the centre of the building
        free = e1 - hinge

        def rot(v, a):
            c, s_ = math.cos(a), math.sin(a)
            return np.array((v[0] * c + v[2] * s_, v[1], -v[0] * s_ + v[2] * c))

        best = min((1, -1), key=lambda sg: np.linalg.norm((hinge + rot(free, sg * math.pi / 2)) - centre))
        action = mid.copy()
        action[1] = lo[1] + 1.0
        mem['doors%s_axis' % n] = axis
        mem['doors%s_action' % n] = [action.tolist()]
        mem['doors%s' % n] = [mid.tolist()]
        doors.append({'name': 'Doors%s' % n, 'selection': 'doors%s' % n, 'angle': best * 1.5707964, 'width': float(s[along])})
    return mem, doors


def model_cfg(name, info):
    doors = info['doors']
    bones = ',\n\t\t\t'.join('"%s", ""' % d["selection"] for d in doors)
    sections = ',\n\t\t\t'.join('"%s"' % d["selection"] for d in doors)
    anims = '\n'.join('''\t\t\tclass {name}
\t\t\t{{
\t\t\t\ttype = "rotation";
\t\t\t\tsource = "{sel}";
\t\t\t\tselection = "{sel}";
\t\t\t\taxis = "{sel}_axis";
\t\t\t\tminValue = 0;
\t\t\t\tmaxValue = 1;
\t\t\t\tangle0 = 0;
\t\t\t\tangle1 = {angle:.7f};
\t\t\t}};'''.format(name=d["name"], sel=d["selection"], angle=d["angle"]) for d in doors)
    return '''class CfgSkeletons
{{
\tclass {name}_skeleton
\t{{
\t\tIsDiscrete = 1;
\t\tSkeletonInherit = "";
\t\tSkeletonBones[] =
\t\t{{
\t\t\t{bones}
\t\t}};
\t}};
}};
class CfgModels
{{
\tclass Default
\t{{
\t\tSections[] = {{}};
\t\tSectionsInherit = "";
\t\tSkeletonName = "";
\t}};
\tclass {name}: Default
\t{{
\t\tSkeletonName = "{name}_skeleton";
\t\tSections[] =
\t\t{{
\t\t\t{sections}
\t\t}};
\t\tclass Animations
\t\t{{
{anims}
\t\t}};
\t}};
}};
'''.format(name=name, bones=bones, sections=sections, anims=anims)


def class_name(name):
    return name if name.lower().startswith('land_') else 'Land_' + name


def config_cpp(name, display, info, game_prefix):
    cls = class_name(name)
    display = (display or name).replace('"', "'")
    doors = info['doors']
    door_cls = ''.join('''\t\t\tclass {name}
\t\t\t{{
\t\t\t\tdisplayName = "door {index}";
\t\t\t\tcomponent = "{name}";
\t\t\t\tsoundPos = "{sel}_action";
\t\t\t\tanimPeriod = 1;
\t\t\t\tinitPhase = 0;
\t\t\t\tinitOpened = 0;
\t\t\t\tsoundOpen = "doorWoodFrontOpen";
\t\t\t\tsoundClose = "doorWoodFrontClose";
\t\t\t\tsoundLocked = "doorWoodFrontRattle";
\t\t\t\tsoundOpenABit = "doorWoodFrontOpenABit";
\t\t\t}};
'''.format(name=d["name"], index=i + 1, sel=d["selection"]) for i, d in enumerate(doors))
    zones = ''.join('''\t\t\t\tclass {name}
\t\t\t\t{{
\t\t\t\t\tclass Health
\t\t\t\t\t{{
\t\t\t\t\t\thitpoints = 1000;
\t\t\t\t\t\ttransferToGlobalCoef = 0;
\t\t\t\t\t}};
\t\t\t\t\tcomponentNames[] = {{"{name}"}};
\t\t\t\t\tfatalInjuryCoef = -1;
\t\t\t\t}};
'''.format(name=d["name"]) for d in doors)
    return '''class CfgPatches
{{
\tclass {name}
\t{{
\t\tunits[] = {{"{cls}"}};
\t\tweapons[] = {{}};
\t\trequiredVersion = 0.1;
\t\trequiredAddons[] = {{"DZ_Data","DZ_Structures","DZ_Structures_Residential"}};
\t}};
}};
class CfgVehicles
{{
\tclass HouseNoDestruct;
\tclass {cls}: HouseNoDestruct
\t{{
\t\tscope = 2;
\t\tdisplayName = "{display}";
\t\tmodel = "\\{prefix}\\{name}.p3d";
\t\tclass Doors
\t\t{{
{door_cls}\t\t}};
\t\tclass DamageSystem
\t\t{{
\t\t\tclass GlobalHealth
\t\t\t{{
\t\t\t\tclass Health
\t\t\t\t{{
\t\t\t\t\thitpoints = 1000;
\t\t\t\t}};
\t\t\t}};
\t\t\tclass DamageZones
\t\t\t{{
{zones}\t\t\t}};
\t\t}};
\t}};
}};
'''.format(name=name, cls=cls, display=display, prefix=game_prefix, door_cls=door_cls, zones=zones)


# ---------------------------------------------------------------- the whole building into the mod
def source_folders(objs):
    """Folders where downloaded models keep their textures: next to the model, textures/, the sub folders."""
    folder = bpy.path.abspath(objs[0].get('dayz_source_folder', '')) or ''
    if not folder:
        return []
    subfolders = [os.path.join(folder, x) for x in (os.listdir(folder) if os.path.isdir(folder) else []) if os.path.isdir(os.path.join(folder, x))]
    return [folder, os.path.join(folder, 'textures'), os.path.join(os.path.dirname(folder), 'textures')] + subfolders


def build(context, objs, root, name, display, log, source=None):
    """The building into <root>\\<name>: textures, the P3D, config.cpp and model.cfg.
    root is the mod folder (<P:>\\<Mod>). Returns (asset folder, files, info)."""
    from .model_check import clear_preview
    from ..utilities import generic as utils

    clear_preview()
    mod = host.safe_name(os.path.basename(root.rstrip('\\/')))
    name = host.safe_name(name)
    item = os.path.join(root, name)
    prefix = '%s\\%s' % (mod, name)
    os.makedirs(utils.long_path(item), exist_ok=True)
    objs = pick_building(VF.source_objects(objs), source, log)
    if not objs:
        raise RuntimeError("No usable building model (only empty meshes, text or helper objects)")
    folders = source_folders(objs)
    seen = []
    for o in objs:
        for m in o.data.materials:
            if m and m not in seen:
                try:
                    WF.attach_textures(m, folders)
                except Exception as error:
                    print("DZOB: textures of %s not attached: %s" % (m.name, error))
                seen.append(m)
    holder = bpy.data.objects.new(name, bpy.data.meshes.new(name))
    context.scene.collection.objects.link(holder)
    try:
        for o in objs:
            for m in (o.data.materials or [None]):
                holder.data.materials.append(m)
        with tempfile.TemporaryDirectory() as tmp:
            slots = host.write_materials(holder, item, prefix, host.tools_dir(), tmp, 'building')
    finally:
        mesh = holder.data
        bpy.data.objects.remove(holder)
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    files, info = build_building(context, objs, name, item, prefix, slots, log)
    with utils.open_long(os.path.join(item, 'config.cpp'), 'w', encoding='utf-8', newline='\n') as handle:
        handle.write(config_cpp(name, display, info, prefix))
    with utils.open_long(os.path.join(item, 'model.cfg'), 'w', encoding='ascii', errors='replace', newline='\n') as handle:
        handle.write(model_cfg(name, info))
    files['config'] = os.path.join(item, 'config.cpp')
    files['model_cfg'] = os.path.join(item, 'model.cfg')
    return item, files, info


__all__ = ('build', 'build_building', 'model_cfg', 'config_cpp', 'class_name', 'pick_building', 'analyze_building', 'DOOR_ATTR')
