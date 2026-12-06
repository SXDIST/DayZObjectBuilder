# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""A large model without decimation: what does not fit into one LOD (binarize accepts at most 65535 vertices) goes into
separate models on proxies. Every proxy model has its own limit; the proxy triangle carries the bone of its part, so
moving parts keep moving.

As much as possible stays in the main model: only the main model carries the hidden selections (body colour, lights)
and the damage materials. The model is never simplified."""
import math

import numpy as np

LIMIT = 58000  # headroom under 65535 (proxy triangles, normal rounding)


def sub_data(data, faces):
    ids = sorted({v for f in faces for v in data['faces'][f]}); remap = {v: i for i, v in enumerate(ids)}
    out = {'verts': np.asarray(data['verts'])[ids], 'faces': [[remap[v] for v in data['faces'][f]] for f in faces],
           'uvs': [data['uvs'][f] for f in faces] if data.get('uvs') is not None else None, 'mat': [data['mat'][f] for f in faces]}
    if data.get('zones'):
        out['zones'] = [data['zones'][f] for f in faces]  # damage zones per face go with the faces
    return out


def slabs(data, count):
    """A part cut into slabs along its length (Blender y) with the same number of faces each."""
    if count <= 1:
        return [data]
    V = np.asarray(data['verts']); cz = np.array([V[f][:, 1].mean() for f in data['faces']])
    order = np.argsort(cz, kind='stable'); out = []
    for chunk in np.array_split(order, count):
        if len(chunk):
            out.append(sub_data(data, sorted(int(i) for i in chunk)))
    return out


def plan(parts, measure, movable, log=None, limit=LIMIT):
    """Decides what goes to proxies. parts: {role: data}; measure(dict) -> vertices after binarization; movable: roles in
    the order they may be moved. Returns (main parts, [(role, data)])."""
    size = {k: measure({k: v}) for k, v in parts.items()}
    if log is not None:
        log['part_vertices'] = dict(size)
    total = sum(size.values())
    if total <= limit:
        return dict(parts), []
    main = dict(parts); moved = []
    for role in movable:
        if total <= limit or role not in main:
            continue
        data = main.pop(role); rest = total - size[role]
        room = limit - rest  # how many vertices of the part still fit into the main model
        if room > 0.25 * limit:
            # a part of it stays in the main model (slabs along the length while they fit), the rest goes to proxies
            pieces = slabs(data, max(2, int(math.ceil(size[role] * 1.1 / room))))
        else:
            pieces = slabs(data, max(1, int(math.ceil(size[role] * 1.1 / limit))))
        kept = []
        for piece in pieces:
            pn = measure({role: piece})
            if room > 0.25 * limit and rest + pn <= limit:
                kept.append(piece); rest += pn
            else:
                moved.append((role, piece))
        if kept:
            main[role] = kept[0] if len(kept) == 1 else _merge(kept)
        total = rest
    if log is not None:
        log['proxy_parts'] = len(moved); log['main_vertices'] = total
    return main, moved


def _merge(pieces):
    verts, faces, uvs, mat = [], [], [], []; off = 0; has_uv = pieces[0].get('uvs') is not None
    for p in pieces:
        verts.append(np.asarray(p['verts'])); faces += [[i + off for i in f] for f in p['faces']]; mat += list(p['mat'])
        if has_uv:
            uvs += list(p['uvs'])
        off += len(p['verts'])
    out = {'verts': np.vstack(verts), 'faces': faces, 'uvs': uvs if has_uv else None, 'mat': mat}
    if all(p.get('zones') for p in pieces):
        out['zones'] = [z for p in pieces for z in p['zones']]
    return out


def export_models(host, scene, out_dir, models, files):
    """Every proxy model into its own p3d with its centre at the origin (in Blender it stays where it is)."""
    import os
    import bpy
    for fname, objs in models:
        saved = [tuple(o.location) for o in objs]
        for o in objs:
            o.location = (0.0, 0.0, 0.0)
        bpy.context.view_layer.update()  # the exporter reads matrix_world
        try:
            path = os.path.join(out_dir, fname + '.p3d'); host._export_p3d_objects(scene, objs, path, 'CUSTOM'); files[fname] = path
        finally:
            for o, loc in zip(objs, saved):
                o.location = loc
            bpy.context.view_layer.update()


def make_models(moved, name, game_prefix, mats, collection, proxies, groups_of, mesh_obj, add_group, set_lod):
    """Proxy models: the centre of the part at the origin (autocenter does not move it when binarized), a triangle in its
    place with the bone of the part. Returns [(file name, [LOD object])]."""
    out = []; counter = {}
    for role, data in moved:
        counter[role] = counter.get(role, 0) + 1
        V = np.asarray(data['verts']); c = (V.min(0) + V.max(0)) * 0.5
        fname = f'{name}_{role}_{counter[role]}'
        o = mesh_obj(f'{fname}_LOD1', V - c, data['faces'], collection, data['uvs'], mats, data['mat'])
        add_group(o, 'camo', range(len(o.data.vertices)))
        set_lod(o, 'RESOLUTION', 0.0, [('autocenter', '0')]); o['dzob_proxy_at'] = [float(x) for x in c]
        o.location = tuple(float(x) for x in c)  # in place in Blender; the export moves it to the origin
        cp = np.array((c[0], c[2], c[1]))  # Blender -> P3D
        proxies[f'\\{game_prefix}\\{fname}.001'] = {'tri': [cp.tolist(), (cp + np.array((0, 0, 0.095))).tolist(), (cp + np.array((0, 0.19, 0))).tolist()],
                                                    'names': tuple(groups_of.get(role, ()))}
        out.append((fname, [o]))
    return out
