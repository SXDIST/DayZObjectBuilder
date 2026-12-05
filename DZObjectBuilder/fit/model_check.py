# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Check the model before anything is built: what the plugin found in it (doors and glass of a building,
wheels of a car, the magazine of a weapon), with the found parts colored right on the model in a
temporary collection.

The generic part is shared by every kind:
    preview(context, mesh, groups)        colored copies of faces of a world space mesh
    preview_objects(context, items)       the same for faces of scene objects
    clear_preview()                       remove the colored preview
    COLORS, T()                           the palette and the message formatting

The preview lives in the same collection as the problem preview of the DZOB asset checks
(utilities.asset), so the clear button of the Check panel removes both.

For buildings, doors can be marked by hand: the selected objects or faces become doors (or "not a
door") and the building build uses that for the hinge, the animation, Geometry and Memory."""

import bmesh
import bpy
import numpy as np


PREVIEW = "DZOB Check"
COLORS = ((0.95, 0.15, 0.1, 1), (1.0, 0.55, 0.05, 1), (0.95, 0.9, 0.1, 1), (0.2, 0.85, 0.25, 1),
          (0.1, 0.7, 0.95, 1), (0.6, 0.3, 0.95, 1), (0.95, 0.3, 0.7, 1), (1, 1, 1, 1))


def T(text, **kw):
    """One line of a result, with {placeholders} filled."""

    try:
        return text.format(**kw)
    except Exception:
        return text


# ------------------------------------------------------------------------------------- preview

def _preview_collection():
    return next((c for c in bpy.data.collections if c.get('dmt_check')), None) or bpy.data.collections.get(PREVIEW)


def clear_preview(context=None):
    collection = _preview_collection()
    while collection is not None:
        for obj in list(collection.objects):
            mesh = obj.data
            bpy.data.objects.remove(obj)
            if mesh is not None and mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        bpy.data.collections.remove(collection)
        collection = _preview_collection()

    for material in [m for m in bpy.data.materials if m.name.startswith('DZOB_check_') and m.users == 0]:
        bpy.data.materials.remove(material)


def _new_collection(context):
    collection = bpy.data.collections.new(PREVIEW)
    collection['dmt_check'] = True
    context.scene.collection.children.link(collection)
    return collection


def _add_marker(collection, name, coords, polygons, color):
    used = sorted({v for polygon in polygons for v in polygon})
    remap = {v: i for i, v in enumerate(used)}
    mesh = bpy.data.meshes.new('DZOB_check_' + name)
    mesh.from_pydata([tuple(coords[v]) for v in used], [], [[remap[v] for v in polygon] for polygon in polygons])
    mesh.update()
    material = bpy.data.materials.new('DZOB_check_' + name)
    material.diffuse_color = color
    mesh.materials.append(material)
    obj = bpy.data.objects.new("Check: " + name, mesh)
    obj.show_in_front = True
    obj.color = color
    obj.hide_select = True
    obj['dzob_check_preview'] = True
    collection.objects.link(obj)
    return obj


def preview(context, me, groups):
    """groups: [(name, [face indices], color)]. The faces are taken from a mesh in world coordinates
    (so they lie exactly on the model) and drawn in front of it."""

    clear_preview()
    collection = _new_collection(context)
    coords = [v.co.copy() for v in me.vertices]
    for name, faces, color in groups:
        if not faces:
            continue
        _add_marker(collection, name, coords, [list(me.polygons[f].vertices) for f in faces], color)
    return collection


def preview_objects(context, items):
    """items: [(object, name, [face indices], color)], faces of scene objects shown in world space."""

    clear_preview()
    collection = _new_collection(context)
    for obj, name, faces, color in items:
        if not faces:
            continue
        coords = [obj.matrix_world @ v.co for v in obj.data.vertices]
        _add_marker(collection, name, coords, [list(obj.data.polygons[f].vertices) for f in faces], color)
    return collection


# --------------------------------------------------------------------------------- buildings

def building_findings(context, parts, log):
    """What the building build will find in the model: [(level, text)], with the doors and the glass
    colored on the model."""

    from . import building_fit as BF
    from . import vehicle_fit as VF

    source = context.scene.dzob_project.source
    objs = BF.pick_building(VF.source_objects(parts), source, log)
    me, P, kind, _face_comp = BF.analyze_building(objs, log)
    try:
        lines = []
        size = np.ptp(P, axis=0)
        lines.append(('INFO', T("Size: {w:.1f} x {d:.1f} m, {h:.1f} m high", w=size[0], d=size[2], h=size[1])))
        if log.get('pose', {}).get('scale', 1.0) != 1.0:
            lines.append(('INFO', "Units: the model was in cm or mm, it will be scaled to metres"))
        if log.get('ignored_objects'):
            lines.append(('WARNING', T("The file has {b} buildings: the one of the Model field is used ({n} objects of the others are left out). "
                                       "Pick another part in the Model field to use another building",
                                       b=log.get('buildings_in_file', 2), n=len(log['ignored_objects']))))

        door_ids = sorted({k for k in kind if k.startswith('door')}, key=lambda s: int(s[4:]))
        how = "marked by hand" if log.get('doors_marked') else "found by name or shape"
        if door_ids:
            lines.append(('OK', T("Doors: {n} ({how}), each opens on its own hinge", n=len(door_ids), how=how)))
            for k in door_ids:
                ids = sorted({v for i, p in enumerate(me.polygons) if kind[i] == k for v in p.vertices})
                s = np.ptp(P[ids], axis=0)
                lines.append(('INFO', T("  door {i}: {w:.2f} m wide, {h:.2f} m high", i=k[4:], w=max(s[0], s[2]), h=s[1])))
                if s[1] < 0.5 or min(s[0], s[2]) > 0.4:
                    lines.append(('WARNING', T("  door {i} is not an upright panel (a floor, a ceiling or a piece of wall?): check what is marked", i=k[4:])))
        else:
            lines.append(('INFO', "Doors: none found. The building will have no opening doors"))
            lines.append(('INFO', "To add doors, select them (objects, or faces in Edit Mode) and press Mark Selected as Door"))
        if log.get('door_share', 0) > 0.5:
            lines.append(('ERROR', T("Doors take {p} % of the building: probably the whole building is marked. Clear the marks and mark only the door faces",
                                     p=int(log['door_share'] * 100))))
        if kind.count('glass'):
            lines.append(('OK', T("Glass: {n} faces (see-through, bullets break it, window collision)", n=kind.count('glass'))))
        if size.max() > 80:
            lines.append(('WARNING', "The building is larger than 80 m"))
        if size.max() < 2:
            lines.append(('WARNING', "The building is smaller than 2 m: check the units"))
        if len(me.polygons) > 300000:
            lines.append(('WARNING', T("{n} faces: a very heavy model for a building", n=len(me.polygons))))

        groups = [(T("door {i}", i=k[4:]), [i for i in range(len(kind)) if kind[i] == k], COLORS[j % 6]) for j, k in enumerate(door_ids)]
        groups.append(("glass", [i for i in range(len(kind)) if kind[i] == 'glass'], (0.3, 0.6, 1.0, 0.6)))
        preview(context, me, groups)
        return lines
    finally:
        bpy.data.meshes.remove(me)


def check_building(context, log, parts=None):
    """DMT's building check: the lines of the result as text."""

    if parts is None:
        from ..ui.tool_dayz import source_parts
        parts = source_parts(context)

    return [text for _level, text in building_findings(context, parts, log)]


# ------------------------------------------------------------------------------- door marks

def mark_door(context, value):
    """Mark the selected objects (Object Mode) or faces (Edit Mode) as doors (1), as "not a door" (-1),
    or clear the mark (0). Returns (count, what was marked) or raises when nothing is selected."""

    from .building_fit import DOOR_ATTR

    count = 0
    if context.mode == 'EDIT_MESH':
        for obj in {o for o in context.objects_in_mode if o.type == 'MESH'}:
            bm = bmesh.from_edit_mesh(obj.data)
            layer = bm.faces.layers.int.get(DOOR_ATTR) or bm.faces.layers.int.new(DOOR_ATTR)
            for face in bm.faces:
                if face.select:
                    face[layer] = value
                    count += 1
            bmesh.update_edit_mesh(obj.data)
        what = T("{n} faces", n=count)
    else:
        objs = [o for o in context.selected_objects if o.type == 'MESH']
        for obj in objs:
            if value:
                obj[DOOR_ATTR] = value
            elif DOOR_ATTR in obj:
                del obj[DOOR_ATTR]
            if not value and DOOR_ATTR in obj.data.attributes:
                obj.data.attributes.remove(obj.data.attributes[DOOR_ATTR])
        count = len(objs)
        what = T("{n} objects", n=count)

    if not count:
        raise RuntimeError("Nothing is selected: select door objects, or the door faces in Edit Mode")

    message = {1: "Marked as door: {what}", -1: "Marked as not a door: {what}", 0: "Door mark cleared: {what}"}[value]
    return count, T(message, what=what)


__all__ = ('PREVIEW', 'COLORS', 'T', 'preview', 'preview_objects', 'clear_preview', 'building_findings', 'check_building', 'mark_door')
