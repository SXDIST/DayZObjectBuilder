# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""General editing tools of DMT ("Arma/RV Assets", "Selections", "model.cfg", "Material Manager")
on top of the DZOB data model. The operators and panels are in ui/tool_dmt_extras.py.

    asset collections   one collection per P3D, marked with Collection.dzob_asset; batch export of all
                        of them through the normal P3D exporter, with a result per asset and a log
    selections          several named selections at once, Memory axes, empty LODs, the selections an
                        asset type needs (hidden selections, doors, ladders)
    favorites           materials (texture + rvmat) kept in the scene and put on faces in one click

DMT kept its own markers (obj.dayz, 'sa_dayz_*' collection keys, face selection attributes); here
everything lives in the DZOB properties, so the regular exporter and panels see it.
"""

import os
import re

import bpy
import mathutils

from ..utilities import data
from ..utilities import generic as utils


# --------------------------------------------------------------------------------------- names

def safe_asset_name(value, fallback="dayz_asset"):
    """File and collection name without the characters Windows forbids."""

    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(value or "").strip())
    name = name.strip(" ._")
    return name or fallback


def batch_export_filename(asset_name):
    return safe_asset_name(asset_name) + ".p3d"


def csv_names(value):
    return [part.strip() for part in str(value or "").split(",") if part.strip()]


# ---------------------------------------------------------------------------------------- LODs

def is_lod(obj):
    return obj is not None and obj.type == 'MESH' and obj.a3ob_properties_object.is_a3_lod and not obj.a3ob_properties_object_proxy.is_a3_proxy


def lod_id(obj):
    return int(obj.a3ob_properties_object.lod)


def lods_in(objects):
    """Top level LOD objects (proxies are exported with their parent LOD)."""

    return [obj for obj in objects if is_lod(obj) and obj.parent is None]


def scope_lods(context):
    """LODs the tools work on: those of the asset's LODs collection (DayZ tab), else the scene's."""

    from ..utilities import asset
    project = getattr(context.scene, "dzob_project", None)
    collection = project.collection if project is not None else None
    return [obj for obj in asset.asset_lods(context.scene, collection) if obj.parent is None]


def first_lod(lods, lod_type):
    return next((obj for obj in lods if lod_id(obj) == lod_type), None)


def new_lod(context, name, lod_type, resolution=0, collection=None):
    """Empty mesh object marked as a LOD, linked to collection (default: the active collection)."""

    mesh = bpy.data.meshes.new(name)
    obj = bpy.data.objects.new(name, mesh)
    (collection or context.collection).objects.link(obj)
    props = obj.a3ob_properties_object
    props.is_a3_lod = True
    props.lod = str(lod_type)
    props.resolution = int(resolution)
    return obj


def memory_lod(context, lods=None, create=False, collection=None):
    """The Memory LOD of the model. A new one goes into the model's LODs collection (DayZ tab)
    when one is set, so the export of the model picks it up, else into the active collection."""

    lods = scope_lods(context) if lods is None else lods
    memory = first_lod(lods, data.LOD.MEMORY)
    if memory is None and create:
        project = getattr(context.scene, "dzob_project", None)
        if collection is None and project is not None and project.collection is not None:
            collection = project.collection
        memory = new_lod(context, "Memory", data.LOD.MEMORY, 0, collection)

    return memory


# --------------------------------------------------------------------------------- selections

def ensure_group(obj, name):
    """Vertex group by name (case insensitive, like the engine), created empty when missing.
    Returns (group, created)."""

    group = obj.vertex_groups.get(name)
    if group is None:
        lowered = name.lower()
        group = next((item for item in obj.vertex_groups if item.name.lower() == lowered), None)
    if group is not None:
        return group, False

    return obj.vertex_groups.new(name=name), True


def assign_selections(obj, names):
    """Put the selected vertices of obj into every selection of names. Works in Edit Mode too.
    Returns the number of vertices assigned."""

    groups = [ensure_group(obj, name)[0] for name in names]

    if obj.mode == 'EDIT':
        import bmesh
        bm = bmesh.from_edit_mesh(obj.data)
        layer = bm.verts.layers.deform.verify()
        selected = [vertex for vertex in bm.verts if vertex.select]
        for vertex in selected:
            for group in groups:
                vertex[layer][group.index] = 1.0
        bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
        return len(selected)

    selected = [vertex.index for vertex in obj.data.vertices if vertex.select]
    for group in groups:
        if selected:
            group.add(selected, 1.0, 'REPLACE')

    return len(selected)


def set_named_property(obj, key, value, overwrite=False):
    """Named property of a LOD (case insensitive key). Returns True when something changed."""

    props = obj.a3ob_properties_object.properties
    item = next((entry for entry in props if entry.name.lower() == key.lower()), None)
    if item is not None and not overwrite:
        return False

    if item is None:
        item = props.add()
        item.name = key

    changed = item.value != value
    item.value = value
    return changed


AXIS_DIRECTIONS = {
    'X': mathutils.Vector((1.0, 0.0, 0.0)),
    'Y': mathutils.Vector((0.0, 1.0, 0.0)),
    'Z': mathutils.Vector((0.0, 0.0, 1.0)),
}


def add_points(obj, world_points, name):
    """Append loose points to a mesh (in object space) and put them into the selection name."""

    if obj.mode != 'OBJECT':
        raise RuntimeError("%s is in Edit Mode: switch to Object Mode first" % obj.name)

    inverse = obj.matrix_world.inverted_safe()
    mesh = obj.data
    start = len(mesh.vertices)
    mesh.vertices.add(len(world_points))
    for offset, point in enumerate(world_points):
        mesh.vertices[start + offset].co = inverse @ mathutils.Vector(point)
    mesh.update()

    group, _created = ensure_group(obj, name)
    group.add(list(range(start, start + len(world_points))), 1.0, 'REPLACE')
    return list(range(start, start + len(world_points)))


def add_axis(context, name, direction='X', length=1.0, location=None, lods=None):
    """Two Memory points named name around the 3D cursor along direction (DMT: +-0.5 m along X).
    Creates the Memory LOD when there is none. Returns (memory, added): added is False when the
    axis already exists."""

    memory = memory_lod(context, lods, create=True)
    if memory.vertex_groups.get(name) is not None:
        return memory, False

    center = mathutils.Vector(location if location is not None else context.scene.cursor.location)
    half = AXIS_DIRECTIONS.get(direction, AXIS_DIRECTIONS['X']) * (length * 0.5)
    add_points(memory, [center - half, center + half], name)
    return memory, True


def add_point(context, name, location=None, lods=None):
    """One Memory point named name at the 3D cursor (unless the selection exists)."""

    memory = memory_lod(context, lods, create=True)
    if memory.vertex_groups.get(name) is not None:
        return memory, False

    add_points(memory, [mathutils.Vector(location if location is not None else context.scene.cursor.location)], name)
    return memory, True


def ladder_memory_names(index):
    from . import validation
    return validation.ladder_memory_names(index)


def prepare_selections(lods, asset_type, animations, hidden_selections, ladders=0):
    """DMT's "prepare selections for the asset type": add the selections and named properties an
    asset needs, never duplicating what is there. The selections are created empty: their points
    and positions are the user's to fill (an axis needs two real points). Returns what was added."""

    from ..utilities import configgen

    changed = []
    visual = [obj for obj in lods if lod_id(obj) == data.LOD.VISUAL]
    geometry = first_lod(lods, data.LOD.GEOMETRY)
    view = first_lod(lods, data.LOD.VIEW_GEOMETRY)
    fire = first_lod(lods, data.LOD.FIRE_GEOMETRY)
    memory = first_lod(lods, data.LOD.MEMORY)

    def ensure(obj, name, note=""):
        if obj is not None and name and ensure_group(obj, name)[1]:
            changed.append("%s: %s%s" % (obj.name, name, note))

    # Hidden selections are named selections of the visual LODs
    for name in csv_names(hidden_selections):
        for obj in visual:
            ensure(obj, name)

    building = asset_type in ('BUILDING', 'PROP')
    if building and geometry is not None and set_named_property(geometry, "class", "house"):
        changed.append("%s: named property class=house" % geometry.name)

    if building:
        for animation in (configgen.animation_dict(item) for item in animations):
            for obj in visual + [geometry, view, fire]:
                ensure(obj, animation["selection"])
            # The door source is the component name of the Doors class; double doors share it
            if animation["source"]:
                for obj in (view, fire):
                    ensure(obj, animation["source"])
            if animation["type"] in ('rotation', 'translation') and animation["memory"]:
                ensure(memory, animation["axis"], " (empty axis: add its two points)")
            ensure(memory, animation["selection"] + "_action")

        for index in range(1, ladders + 1):
            base = "ladder%d" % index
            ensure(view, base)
            for name in ladder_memory_names(index):
                ensure(memory, name)

    return changed


# --------------------------------------------------------------------------- asset collections

def asset_collections():
    return sorted((collection for collection in bpy.data.collections if collection.dzob_asset.is_asset), key=lambda collection: collection.name.lower())


def asset_name(collection):
    return collection.dzob_asset.asset_name.strip() or collection.name


def collection_lods(collection):
    return lods_in(collection.all_objects)


def make_asset_collection(context, name):
    """New collection under the scene collection, marked as an asset."""

    collection = bpy.data.collections.new(safe_asset_name(name, "Asset") + " LODs")
    context.scene.collection.children.link(collection)
    collection.dzob_asset.is_asset = True
    collection.dzob_asset.asset_name = safe_asset_name(name)
    return collection


def add_lods_to_collection(collection, objects):
    """Link the LODs among objects (and their proxies) into collection; their other collections
    stay. Returns (LODs found, newly linked)."""

    lods = lods_in(objects)
    linked = 0
    for obj in lods:
        for item in [obj] + [child for child in obj.children if child.a3ob_properties_object_proxy.is_a3_proxy]:
            if collection.objects.get(item.name) is None:
                collection.objects.link(item)
                if item is obj:
                    linked += 1

    return len(lods), linked


def export_lods(context, lods, filepath):
    """Write lods (top level LOD objects; their proxies come along) to filepath with the P3D exporter.
    Hidden objects and excluded collections are fine. Returns the exported LOD type names."""

    if not lods:
        raise RuntimeError("No LOD objects to export")

    before = os.path.getmtime(utils.long_path(filepath)) if os.path.isfile(utils.long_path(filepath)) else None
    if context.object and context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

    with context.temp_override(selected_objects=list(lods), selected_editable_objects=list(lods)):
        result = bpy.ops.dzob.export_p3d(filepath=filepath, use_selection=True, visible_only=False)

    if 'FINISHED' not in result or not os.path.isfile(utils.long_path(filepath)):
        raise RuntimeError("the P3D exporter failed (see the system console)")
    if before is not None and os.path.getmtime(utils.long_path(filepath)) == before:
        raise RuntimeError("the P3D exporter did not write the file (see the system console)")

    return read_lod_names(filepath)


def read_lod_names(filepath):
    """LOD names of a written MLOD, read back from the file."""

    from ..io import data_p3d
    from ..utilities import lod as lodutils

    with utils.open_long(filepath, "rb") as file:
        model = data_p3d.P3D_MLOD.read(file)

    names = []
    for lod in model.lods:
        index, resolution = lod.resolution.get()
        names.append(lodutils.format_lod_name(index, resolution))

    return names


WEAPON_REQUIRED = (data.LOD.GEOMETRY, data.LOD.MEMORY, data.LOD.VIEW_GEOMETRY, data.LOD.FIRE_GEOMETRY)


def batch_export(context, directory, overwrite=False, log_filename="dzob_batch_export.log", collections=None):
    """Export every asset collection to <directory>\\<subfolder>\\<file>.p3d.

    Returns (results, summary, log path); results are dicts with status ('DONE', 'WARNING',
    'SKIPPED', 'ERROR'), asset, path, lods and detail."""

    directory = os.path.abspath(directory)
    results = []

    def add(status, name, path="", count=0, detail=""):
        results.append({"status": status, "asset": name, "path": path, "lods": count, "detail": detail})

    for collection in (asset_collections() if collections is None else collections):
        settings = collection.dzob_asset
        name = asset_name(collection)
        subdir = settings.subfolder.replace("/", "\\").strip("\\ ")
        if ".." in subdir.split("\\"):
            add('ERROR', name, detail="The subfolder must not contain ..")
            continue

        target = os.path.abspath(os.path.join(directory, *[part for part in subdir.split("\\") if part]))
        if os.path.commonpath((directory, target)) != directory:
            add('ERROR', name, detail="The subfolder points outside the output folder")
            continue

        filename = settings.filename.strip() or batch_export_filename(name)
        path = os.path.join(target, batch_export_filename(os.path.splitext(os.path.basename(filename))[0]))
        if os.path.exists(utils.long_path(path)) and not overwrite:
            add('SKIPPED', name, path, detail="The file exists and overwriting is off")
            continue

        lods = collection_lods(collection)
        if settings.weapon:
            # Weapons have no LandContact, and these four LODs are required
            lods = [obj for obj in lods if lod_id(obj) != data.LOD.LANDCONTACT]
            missing = [data.lod_info[item][0] for item in WEAPON_REQUIRED if not any(lod_id(obj) == item for obj in lods)]
            if missing:
                add('ERROR', name, path, detail="Weapon LODs missing: " + ", ".join(missing))
                continue

        if not lods:
            add('ERROR', name, path, detail="The collection has no LOD objects")
            continue

        try:
            os.makedirs(utils.long_path(target), exist_ok=True)
            names = export_lods(context, lods, path)
        except Exception as ex:
            add('ERROR', name, path, detail=str(ex))
            continue

        if len(names) < len(lods):
            add('WARNING', name, path, len(names), "Only %d of %d LODs exported (failed validation, see the system console)" % (len(names), len(lods)))
        else:
            add('DONE', name, path, len(names), "LODs: " + ", ".join(names))

    counts = {status: sum(1 for item in results if item["status"] == status) for status in ('DONE', 'WARNING', 'SKIPPED', 'ERROR')}
    summary = "Batch export: %d done, %d with warnings, %d skipped, %d failed" % (counts['DONE'], counts['WARNING'], counts['SKIPPED'], counts['ERROR'])
    first_error = next((item for item in results if item["status"] == 'ERROR'), None)
    if first_error:
        summary += ". %s: %s" % (first_error["asset"], first_error["detail"])

    log_path = ""
    if log_filename.strip():
        log_path = os.path.join(directory, safe_asset_name(os.path.splitext(log_filename.strip())[0], "dzob_batch_export") + ".log")
        lines = [summary, "", "STATUS | ASSET | LODS | FILE | DETAIL"]
        lines += ["%s | %s | %d | %s | %s" % (item["status"], item["asset"], item["lods"], item["path"], item["detail"]) for item in results]
        try:
            with utils.open_long(log_path, "w", encoding="utf-8") as file:
                file.write("\n".join(lines) + "\n")
        except Exception as ex:
            add('ERROR', "Log", log_path, detail="The log could not be written: %s" % ex)
            log_path = ""

    return results, summary, log_path


# ----------------------------------------------------------------------------------- favorites

def find_or_create_material(name, texture, rvmat):
    """A material with exactly this texture and rvmat (DMT's unique_material), made when missing."""

    from . import host

    texture = texture or ""
    rvmat = rvmat or ""
    for material in bpy.data.materials:
        if material.library is None and host.material_paths(material) == (texture, rvmat):
            return material

    material = bpy.data.materials.new(name or os.path.splitext(os.path.basename(rvmat.replace("\\", "/")))[0] or "RVMat")
    host.set_material_paths(material, texture, rvmat)
    return material


def material_slot(obj, material):
    materials = obj.data.materials
    for index, item in enumerate(materials):
        if item == material:
            return index

    materials.append(material)
    return len(materials) - 1


def apply_material(obj, material, whole_object=False):
    """Put material on the selected faces of obj (all faces when whole_object or none are selected).
    Returns the number of faces changed."""

    index = material_slot(obj, material)
    changed = 0
    if obj.mode == 'EDIT':
        import bmesh
        bm = bmesh.from_edit_mesh(obj.data)
        for face in bm.faces:
            if whole_object or face.select:
                face.material_index = index
                changed += 1
        bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
    else:
        selected = [polygon for polygon in obj.data.polygons if polygon.select]
        for polygon in (obj.data.polygons if whole_object or not selected else selected):
            polygon.material_index = index
            changed += 1

    obj.active_material_index = index
    return changed


def fire_geometry_targets(context):
    """The Fire Geometry LOD to put a penetration material on: the active object when it is one,
    else every Fire Geometry LOD of the asset."""

    obj = context.object
    if is_lod(obj) and lod_id(obj) == data.LOD.FIRE_GEOMETRY:
        return [obj]

    return [item for item in scope_lods(context) if lod_id(item) == data.LOD.FIRE_GEOMETRY]


__all__ = ('safe_asset_name', 'batch_export_filename', 'csv_names', 'scope_lods', 'memory_lod', 'new_lod',
           'assign_selections', 'set_named_property', 'add_axis', 'add_point', 'prepare_selections',
           'asset_collections', 'make_asset_collection', 'add_lods_to_collection', 'collection_lods',
           'export_lods', 'batch_export', 'find_or_create_material', 'apply_material', 'fire_geometry_targets')
