# The bridge between the fit modules ported from DayZ Model Tools and the rest of the add-on.
#
# The fit modules were written against DMT's own add-on: an object property group `obj.dayz` for LOD
# markers, `material['dayz_texture']` for texture paths, and a small MLOD writer. This module gives
# them the same functions on top of DZOB:
#
#   - LOD markers live in the normal DZOB properties (a3ob_properties_object), so everything the fit
#     modules build shows up and stays editable in the Object Builder panels.
#   - Texture and material paths are read from the DMT custom properties when set (that is what the
#     fit modules write) and fall back to a3ob_properties_material; export copies them back into
#     a3ob_properties_material.
#   - Textures are written by utilities.texset_export, packing by utilities.dayz_tools.
#
# Write new code against the plain names (set_lod, export_p3d_objects); the underscored aliases at
# the bottom exist for the ported modules.


import os
import re
import json
import base64

import bpy

from . import p3d as P
from ..utilities import generic as utils
from ..utilities import data
from ..utilities import dayz_tools


# ------------------------------------------------------------------------------------------- LODs

# DMT LOD type names -> DZOB LOD ids
LOD_IDS = {
    'RESOLUTION': data.LOD.VISUAL,
    'VIEW': data.LOD.VIEW_PILOT,
    'SHADOW': data.LOD.SHADOW,
    'EDIT': data.LOD.EDIT,
    'GEOMETRY': data.LOD.GEOMETRY,
    'GEOMETRY_BUOYANCY': data.LOD.GEOMETRY_BUOY,
    'GEOMETRY_PHYSX': data.LOD.GEOMETRY_PHYSX,
    'MEMORY': data.LOD.MEMORY,
    'LANDCONTACT': data.LOD.LANDCONTACT,
    'ROADWAY': data.LOD.ROADWAY,
    'PATHS': data.LOD.PATHS,
    'HITPOINTS': data.LOD.HITPOINTS,
    'VIEW_GEOMETRY': data.LOD.VIEW_GEOMETRY,
    'FIRE_GEOMETRY': data.LOD.FIRE_GEOMETRY,
    'VIEW_CARGO_GEOMETRY': data.LOD.VIEW_CARGO_GEOMETRY,
    'VIEW_CARGO_FIRE_GEOMETRY': data.LOD.VIEW_CARGO_FIRE_GEOMETRY,
    'VIEW_COMMANDER': data.LOD.VIEW_COMMANDER,
    'VIEW_COMMANDER_GEOMETRY': data.LOD.VIEW_COMMANDER_GEOMETRY,
    'VIEW_COMMANDER_FIRE_GEOMETRY': data.LOD.VIEW_COMMANDER_FIRE_GEOMETRY,
    'VIEW_PILOT_GEOMETRY': data.LOD.VIEW_PILOT_GEOMETRY,
    'VIEW_PILOT_FIRE_GEOMETRY': data.LOD.VIEW_PILOT_FIRE_GEOMETRY,
    'VIEW_GUNNER_GEOMETRY': data.LOD.VIEW_GUNNER_GEOMETRY,
    'VIEW_GUNNER_FIRE_GEOMETRY': data.LOD.VIEW_GUNNER_FIRE_GEOMETRY,
    'SUB_PARTS': data.LOD.SUBPARTS,
    'SHADOW_CARGO': data.LOD.SHADOW_VIEW_CARGO,
    'SHADOW_PILOT': data.LOD.SHADOW_VIEW_PILOT,
    'SHADOW_GUNNER': data.LOD.SHADOW_VIEW_GUNNER,
    'WRECK': data.LOD.WRECKAGE,
}
LOD_NAMES = {value: key for key, value in LOD_IDS.items()}
LOD_NAMES[data.LOD.VIEW_GUNNER] = 'VIEW'
LOD_NAMES[data.LOD.VIEW_CARGO] = 'VIEW'

# Fixed resolutions of the special LODs, as DMT's writer expects them
SPECIAL_RES = {value: key for key, value in P.LOD_TYPES.items()}
SPECIAL_RES['VIEW'] = 1000.0


def from_bl(vector):
    """Blender (x, y, z) -> P3D (x, z, y)."""

    return (vector[0], vector[2], vector[1])


def rev(items):
    return list(items)


def weight_encode(weight):
    """Selection weight byte as Object Builder stores it: 1 is full weight, 255 the smallest."""

    if weight <= 0.0001:
        return 0
    if weight >= 0.995:
        return 1

    return max(2, min(255, int(round((1.0 - weight) * 255.0)) + 1))


def set_lod(obj, lod_type, resolution=0.0, props=()):
    """Mark a mesh object as a LOD. lod_type is a DMT name ('RESOLUTION', 'GEOMETRY', ...)."""

    lod_id = LOD_IDS.get(lod_type, data.LOD.VISUAL)
    object_props = obj.a3ob_properties_object
    object_props.is_a3_lod = True
    object_props.lod = str(lod_id)
    if lod_id == data.LOD.VISUAL:
        object_props.resolution = int(round(resolution))
    elif lod_id in data.lod_has_resolution:
        object_props.resolution = int(round(resolution - {data.LOD.SHADOW: 1e4, data.LOD.EDIT: 2e4, data.LOD.VIEW_CARGO: 1.2e3}.get(lod_id, 0)))
    else:
        object_props.resolution = 0

    object_props.properties.clear()
    for key, value in props:
        item = object_props.properties.add()
        item.name = str(key)
        item.value = str(value)

    return obj


def is_lod(obj):
    return getattr(obj, "type", None) == 'MESH' and obj.a3ob_properties_object.is_a3_lod


def lod_type_of(obj):
    """DMT name of the LOD type of an object ('' when it is not a LOD)."""

    if not is_lod(obj):
        return ''

    return LOD_NAMES.get(int(obj.a3ob_properties_object.lod), 'RESOLUTION')


def lod_resolution(obj):
    """P3D resolution signature of a LOD object."""

    object_props = obj.a3ob_properties_object
    lod_id = int(object_props.lod)
    if lod_id == data.LOD.VISUAL:
        return float(object_props.resolution)

    from ..io.data_p3d import P3D_LOD_Resolution
    value = P3D_LOD_Resolution.encode(lod_id, object_props.resolution)
    return float(value if value is not None else object_props.resolution)


def lod_properties(obj):
    return [(item.name, item.value) for item in obj.a3ob_properties_object.properties if item.name]


# --------------------------------------------------------------------------------------- materials

def material_paths(material):
    """(texture, rvmat) of a material: the DMT custom properties first, then the DZOB properties."""

    if material is None:
        return '', ''

    texture = material.get('dayz_texture', '')
    rvmat = material.get('dayz_rvmat', '')
    props = getattr(material, "a3ob_properties_material", None)
    if props is not None:
        if not texture:
            texture = props.color_raw if props.texture_type == 'CUSTOM' else props.texture_path
        if not rvmat:
            rvmat = props.material_path

    return texture, rvmat


def set_material_paths(material, texture, rvmat):
    if material is None:
        return

    material['dayz_texture'] = texture or ''
    material['dayz_rvmat'] = rvmat or ''
    from ..utilities import texset_export
    texset_export.apply_to_material(material, texture or '', rvmat or '')


# Asset kinds of the fit modules -> asset types of the texture writer
_TEXSET_TYPES = {
    'clothing': 'CLOTHING',
    'item': 'ITEM',
    'weapon': 'WEAPON',
    'vehicle': 'VEHICLE',
    'building': 'BUILDING',
    'creature': 'CREATURE',
}


def write_materials(target, item_dir, game_prefix, tools=None, tmp=None, kind='clothing'):
    """Texture set and rvmats for every material slot of target. Returns [(texture, rvmat)] per slot.

    Same contract as DMT's clothing_package.write_materials: the textures land in <item_dir>/data,
    named <target>_<slot>, and are converted to PAA right away."""

    from ..utilities import texset_export

    project = bpy.context.scene.dzob_project
    data_dir = os.path.join(item_dir, "data")
    os.makedirs(utils.long_path(data_dir), exist_ok=True)

    writer = texset_export.TexsetWriter(
        prefs(),
        data_dir,
        game_prefix.rstrip("\\") + "\\data",
        _TEXSET_TYPES.get(kind, 'ITEM'),
        int(project.texture_size),
        project.default_surface,
        project.convert_paa and bool(tools_dir()),
        project.damage_materials
    )

    slots = []
    for index, material in enumerate(list(target.data.materials) or [None]):
        texture, rvmat, surface = writer.material(material, "%s_%d" % (target.name, index))
        if material is not None:
            material['dayz_surface_used'] = surface
        slots.append((texture, rvmat))

    errors = writer.convert_all()
    for error in errors:
        print("DZOB: texture conversion:", error)

    return slots


# ------------------------------------------------------------------------------------------ export

def mesh_to_lod(obj):
    """One Blender LOD object -> fit.p3d.LOD, the way DMT wrote it (with the DZOB LOD markers)."""

    from . import compat

    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph)
    try:
        if any(len(polygon.vertices) > 4 for polygon in mesh.polygons):
            raise RuntimeError("%s: n-gons with more than 4 sides must be triangulated before export" % obj.name)

        if not mesh.attributes.get('p3d_corner_normal') and len(mesh.polygons):
            # Closed parts with their faces pointing in come out inside out in game: fix a temporary copy
            try:
                import bmesh
                from . import weapon_fit
                bm = bmesh.new()
                bm.from_mesh(mesh)
                if weapon_fit.fix_closed_normals(bm):
                    bm.to_mesh(mesh)
                    mesh.update()
                bm.free()
            except Exception as error:
                print("DZOB: normal check skipped:", error)

        world = obj.matrix_world
        normal_matrix = world.to_3x3().inverted_safe().transposed()
        order = (lambda items: list(items)[::-1]) if world.determinant() < 0 else rev
        points = [from_bl(world @ vertex.co) for vertex in mesh.vertices]
        point_flags = _read_attr(mesh, 'p3d_point_flags') or [0] * len(points)

        if not mesh.attributes.get('p3d_corner_normal'):
            compat.ensure_corner_normals(mesh)

        normals = []
        normal_index = {}
        preserved = mesh.attributes.get('p3d_corner_normal')
        loop_to_normal = {}
        for loop in mesh.loops:
            # P3D stores the normals pointing in
            normal = from_bl(preserved.data[loop.index].vector) if preserved else from_bl((normal_matrix @ -loop.normal).normalized())
            key = tuple(round(float(value), 7) for value in normal)
            index = normal_index.get(key)
            if index is None:
                index = len(normals)
                normal_index[key] = index
                normals.append(tuple(normal))
            loop_to_normal[loop.index] = index

        uv_layers = list(mesh.uv_layers)[:8]
        faces = []
        uvsets = {index: [] for index in range(len(uv_layers))}
        face_flags = _read_attr(mesh, 'p3d_face_flags') or [0] * len(mesh.polygons)
        for polygon_index, polygon in enumerate(mesh.polygons):
            loops = order(list(polygon.loop_indices))
            vertices = order(list(polygon.vertices))
            normal_indices = [loop_to_normal[index] for index in loops]
            uvs = [(uv_layers[0].data[index].uv.x, 1.0 - uv_layers[0].data[index].uv.y) for index in loops] if uv_layers else [(0.0, 0.0)] * len(loops)
            for uv_index, layer in enumerate(uv_layers):
                uvsets[uv_index].extend((layer.data[index].uv.x, 1.0 - layer.data[index].uv.y) for index in loops)

            material = mesh.materials[polygon.material_index] if polygon.material_index < len(mesh.materials) else None
            texture, rvmat = material_paths(material)
            if (not texture or not rvmat) and polygon.material_index < len(obj.data.materials):
                # Evaluated meshes can drop custom material properties: the source slot has them
                texture, rvmat = material_paths(obj.data.materials[polygon.material_index])
            faces.append(P.Face(vertices, normal_indices, uvs, int(face_flags[polygon_index]) if polygon_index < len(face_flags) else 0, texture, rvmat))

        if not uvsets:
            uvsets = {0: [uv for face in faces for uv in face.uvs]}

        lod_name = lod_type_of(obj)
        resolution = SPECIAL_RES.get(lod_name, lod_resolution(obj))
        lod = P.LOD(resolution, points, point_flags, normals, faces, uv_sets=uvsets)
        lod.properties = lod_properties(obj)

        mass = mesh.attributes.get('p3d_mass') or mesh.attributes.get('a3ob_mass')
        if mass:
            lod.mass = [item.value for item in mass.data]
        elif lod_name == 'GEOMETRY':
            total = getattr(bpy.context.scene.dzob_project, "weight", 0) / 1000.0
            lod.mass = [total / max(1, len(points))] * len(points)

        try:
            lod.sharp_edges = [tuple(edge.vertices) for edge in mesh.edges if edge.use_edge_sharp]
        except Exception:
            lod.sharp_edges = []

        try:
            mapping = json.loads(obj.get('dayz_selection_map', '[]'))
        except Exception:
            mapping = []
        mapped = {item['name']: item for item in mapping if 'name' in item}
        names = list(mapped)
        for group in obj.vertex_groups:
            if group.name not in names:
                names.append(group.name)

        for name in names:
            group = obj.vertex_groups.get(name)
            point_weights = bytearray(len(points))
            if group:
                for vertex in mesh.vertices:
                    for entry in vertex.groups:
                        if entry.group == group.index:
                            point_weights[vertex.index] = weight_encode(entry.weight)
                            break
            elif name in mapped:
                point_weights = bytearray((_read_attr(mesh, mapped[name].get('w', '')) + [0] * len(points))[:len(points)])

            face_weights = bytearray(len(mesh.polygons))
            item = mapped.get(name)
            if item:
                face_weights = bytearray((_read_attr(mesh, item.get('f', '')) + [0] * len(face_weights))[:len(face_weights)])
            else:
                # A face belongs to the selection when all of its points do
                for polygon_index, polygon in enumerate(mesh.polygons):
                    if all(point_weights[index] for index in polygon.vertices):
                        face_weights[polygon_index] = 1
            lod.selections.append(P.Selection(name, bytes(point_weights), bytes(face_weights)))

        try:
            lod.unknown_tags = [P.Tag(item['name'], base64.b64decode(item['data']), int(item.get('active', 1))) for item in json.loads(obj.get('dayz_unknown_tags', '[]'))]
        except Exception:
            pass

        return lod
    finally:
        try:
            evaluated.to_mesh_clear()
        except Exception:
            pass


def _read_attr(mesh, name, default=0):
    attribute = mesh.attributes.get(name) if name else None
    return [getattr(item, 'value', default) for item in attribute.data] if attribute else []


def lod_objects_from_candidates(candidates):
    return [obj for obj in candidates if is_lod(obj)]


WEAPON_REQUIRED = ('GEOMETRY', 'MEMORY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY')


def export_p3d_objects(scene, candidates, filepath, asset_type=None, export_only_visible=False):
    """Write the LOD objects among candidates to one MLOD P3D. Returns (count, [LOD names])."""

    all_lods = lod_objects_from_candidates(list(candidates))
    objects = [obj for obj in all_lods if not export_only_visible or not obj.hide_get()]
    weapon = asset_type == 'WEAPON'
    if weapon:
        objects = [obj for obj in objects if lod_type_of(obj) != 'LANDCONTACT']

    if not objects:
        raise RuntimeError("No LOD objects to export")

    objects.sort(key=lambda obj: SPECIAL_RES.get(lod_type_of(obj), lod_resolution(obj)))

    # Binarize refuses LODs over 65535 vertices ("Too many vertices")
    try:
        from . import weapon_fit
        for obj in objects:
            if lod_type_of(obj) == 'RESOLUTION':
                weapon_fit.protect_and_fit(bpy.context, obj)
    except Exception as error:
        if type(error).__name__ == 'VertexLimitError':
            raise
        print("DZOB: vertex limit not checked:", error)

    lods = []
    for obj in objects:
        lod = mesh_to_lod(obj)
        if weapon and P.lod_type(lod.resolution) in {'VIEW_GEOMETRY', 'FIRE_GEOMETRY'}:
            lod.mass = None
        lods.append(lod)

        for material in obj.data.materials:
            if material is not None and material.get('dayz_texture', None) is not None:
                texture, rvmat = material_paths(material)
                set_material_paths(material, texture, rvmat)

    os.makedirs(utils.long_path(os.path.dirname(filepath)), exist_ok=True)
    P.write_p3d(P.P3D(lods), utils.long_path(filepath))
    exported = [P.lod_type(lod.resolution) for lod in P.read_p3d(utils.long_path(filepath)).lods]
    if weapon:
        missing = [name for name in WEAPON_REQUIRED if name not in exported]
        if missing:
            raise RuntimeError("Weapon export: the P3D is missing " + ", ".join(missing))

    return len(objects), [name.replace('_', ' ').title() for name in exported]


# ------------------------------------------------------------------------------- paths and tools

def prefs():
    from .. import get_prefs
    return get_prefs()


def tools_dir(_settings=None):
    return dayz_tools.tools_dir(prefs())


def game_dir(_settings=None):
    return dayz_tools.game_dir(prefs())


def project_root():
    root = prefs().project_root
    return os.path.normpath(utils.abspath(root)) if root else ""


def mod_root(context=None):
    """<P:>\\<Mod>, the folder every asset of the mod is written into."""

    context = context or bpy.context
    root = project_root()
    mod = safe_name(context.scene.dzob_project.mod_name)
    return os.path.join(root, mod) if root else ""


def pbo_output():
    output = bpy.context.scene.dzob_project.pbo_output
    return os.path.normpath(utils.abspath(output)) if output else ""


def safe_name(value):
    return re.sub(r'[^A-Za-z0-9_]', '_', value or '').strip('_') or 'dzob_item'


def build_mod(mod_root_dir, mod_name, game=None, tools=None, log=None):
    """Binarize and pack a whole mod folder into <output>\\@<mod>\\Addons\\<mod>.pbo. Returns (pbo, messages)."""

    project = bpy.context.scene.dzob_project
    output = pbo_output() or game or game_dir() or project_root()
    if not output:
        raise RuntimeError("Set the PBO output folder: no DayZ game folder was found")

    destination = os.path.join(output, "@" + mod_name, "Addons")
    import tempfile
    import shutil
    temp = tempfile.mkdtemp(prefix="dzob_build_")
    try:
        sign_key = utils.abspath(project.sign_key) if project.sign_key else ""
        return dayz_tools.build_pbo(prefs(), mod_root_dir, destination, mod_name, project_root(), temp, sign_key, project.binarize)
    finally:
        shutil.rmtree(temp, ignore_errors=True)


# Names the ported modules call
_export_p3d_objects = export_p3d_objects
_lod_objects_from_candidates = lod_objects_from_candidates
_set_lod = set_lod
