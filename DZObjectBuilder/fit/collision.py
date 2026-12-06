# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""Collision and special LODs for any model: Geometry, View and Fire Geometry, Memory, LandContact and the
visual LODs 0-5, in the plain, Infected, Animal and Weapon modes of DMT's LOD panel.

Where DZOB's own LOD generator (utilities/lodgen) does the same job it is reused: the tight box around
the model and the standard Memory points come from there. What it does not have lives here: the
"by model" shapes (a simplified copy split into components), the penetration material of Fire
Geometry, mass spread over the points, the closed-mesh check, LandContact, the visual LOD levels
0-5 that never duplicate an existing level, and the creature and weapon templates.

The Infected and Weapon templates are vanilla special LODs, so they are not shipped: the vanilla
library builds them from P:\\DZ (library parts "infected_special_lods" and "weapon_special_lods")."""

import os
import re

import bmesh
import bpy
from mathutils import Vector

from . import host
from . import dayz_lod


GEOMETRY_PROPS = {
    'INFECTED': (('class', 'man'),),
    'ANIMAL': (('autocenter', '0'),),
    'WEAPON': (('autocenter', '0'), ('canocclude', '0'), ('canbeoccluded', '1')),
}
DEFAULT_GEOMETRY_PROPS = (('autocenter', '0'), ('lodnoshadow', '1'))

TEMPLATE_LIBRARY = {
    'INFECTED': ("infected_special_lods", "Infected special LODs"),
    'WEAPON': ("weapon_special_lods", "Weapon special LODs"),
}

VISUAL_LEVELS = (1.00, 0.80, 0.60, 0.40, 0.25, 0.12)  # detail kept in LOD 0..5
WEAPON_MEMORY = ('usti hlavne', 'konec hlavne', 'nabojnicestart', 'nabojniceend', 'bolt_axis', 'trigger_axis', 'eye',
                 'boundingbox_min', 'boundingbox_max', 'invview', 'magazine')


# ------------------------------------------------------------------------------------- helpers

def to_bl(point):
    return (point[0], point[2], point[1])


def weight_decode(value):
    """Selection weight byte as Object Builder stores it: 1 is full weight, 255 the smallest."""

    if value == 0:
        return 0.0
    return max(0.0, min(1.0, 1.0 - (value - 1) / 255.0))


def target_collection(context, source=None):
    """Generated LODs go next to their source model."""

    if source is not None and source.users_collection:
        collection = source.users_collection[0]
        if collection.name in bpy.data.collections or collection == context.scene.collection:
            return collection
    return context.collection or context.scene.collection


def resolve_source(context, exclude=None):
    """The mesh the LODs are made from: the active visual mesh, else the most detailed visual LOD,
    else a plain mesh of the scene. A special LOD (an old Fire Geometry box) is never used."""

    def valid(obj):
        return bool(obj and obj is not exclude and obj.type == 'MESH' and len(obj.data.vertices))

    active = getattr(context, 'object', None)
    if valid(active) and (not host.is_lod(active) or host.lod_type_of(active) == 'RESOLUTION'):
        return active

    resolution = []
    plain = []
    for obj in context.scene.objects:
        if not valid(obj) or obj.get('dzob_check_preview'):
            continue
        if host.is_lod(obj):
            if host.lod_type_of(obj) == 'RESOLUTION':
                resolution.append((obj.get('dayz_lod_level', 999999), host.lod_resolution(obj), obj.name, obj))
        else:
            plain.append(obj)

    if resolution:
        resolution.sort(key=lambda item: item[:3])
        return resolution[0][3]

    return plain[0] if plain else None


def remove_existing(obj):
    if obj is None:
        return
    mesh = obj.data if obj.type == 'MESH' else None
    bpy.data.objects.remove(obj, do_unlink=True)
    if mesh is not None and mesh.users == 0:
        bpy.data.meshes.remove(mesh)


def create_generated_lod(name, lod_type, verts, faces, collection, props=()):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(v) for v in verts], [], [tuple(f) for f in faces])
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    host.set_lod(obj, lod_type, dayz_lod.SPECIAL_RES.get(lod_type, 0.0), props)
    return obj


def add_properties(obj, props):
    """Add named properties that are not there yet (by name, without case)."""

    items = obj.a3ob_properties_object.properties
    for key, value in props:
        if not any(item.name.lower() == key for item in items):
            item = items.add()
            item.name = key
            item.value = value


def clear_components(obj):
    for group in list(obj.vertex_groups):
        if re.match(r'(?i)^component\d+$', group.name):
            obj.vertex_groups.remove(group)


def add_component01(obj):
    clear_components(obj)
    group = obj.vertex_groups.new(name='Component01')
    group.add(list(range(len(obj.data.vertices))), 1.0, 'REPLACE')


def component_count(obj):
    return len([group for group in obj.vertex_groups if re.match(r'(?i)^component\d+$', group.name)])


def rebuild_components(obj):
    """One ComponentXX selection per separate part of the mesh (Geometry, View and Fire need them)."""

    clear_components(obj)
    components = dayz_lod.components_from_mesh(obj.data)
    for index, verts in enumerate(components, 1):
        group = obj.vertex_groups.new(name="Component%02d" % index)
        if verts:
            group.add(verts, 1.0, 'REPLACE')
    return len(components)


def apply_mass(obj, total_mass):
    """Spread total_mass (kg) evenly over the points, in the vertex mass layer DZOB's mass tools use."""

    if obj is None or obj.type != 'MESH':
        return
    mesh = obj.data
    old = mesh.attributes.get('p3d_mass')
    if old is not None:
        mesh.attributes.remove(old)
    layer = mesh.attributes.get('a3ob_mass') or mesh.attributes.new('a3ob_mass', 'FLOAT', 'POINT')
    per_vertex = float(total_mass) / max(1, len(mesh.vertices))
    layer.data.foreach_set('value', [per_vertex] * len(mesh.vertices))


def total_mass_of(obj):
    layer = obj.data.attributes.get('a3ob_mass') or obj.data.attributes.get('p3d_mass')
    return sum(item.value for item in layer.data) if layer else 0.0


def mesh_closed_info(obj):
    """(closed, boundary edges, non-manifold edges, loose edges)."""

    if obj is None or obj.type != 'MESH':
        return False, 0, 0, 0
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        boundary = sum(1 for edge in bm.edges if len(edge.link_faces) == 1)
        loose = sum(1 for edge in bm.edges if len(edge.link_faces) == 0)
        nonmanifold = sum(1 for edge in bm.edges if len(edge.link_faces) != 2)
        return nonmanifold == 0, boundary, nonmanifold, loose
    finally:
        bm.free()


def _mesh_closed(mesh):
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        return len(bm.faces) > 0 and all(len(edge.link_faces) == 2 for edge in bm.edges)
    finally:
        bm.free()


def open_faces(obj):
    """Faces on open or non-manifold edges (for the colored preview)."""

    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        return sorted({face.index for edge in bm.edges if len(edge.link_faces) not in (0, 2) for face in edge.link_faces})
    finally:
        bm.free()


def local_bounds(obj):
    points = [vertex.co for vertex in obj.data.vertices]
    if not points:
        return None, None
    return (Vector((min(p.x for p in points), min(p.y for p in points), min(p.z for p in points))),
            Vector((max(p.x for p in points), max(p.y for p in points), max(p.z for p in points))))


# ---------------------------------------------------------------------------------- shapes

def box_lod(context, source, collection, name, lod_type, props=()):
    """Tight box around the model (DZOB's LOD generator box), Component01."""

    from ..utilities.lodgen import utils as lodgen_utils

    obj = bpy.data.objects.new(name, bpy.data.meshes.new(name))
    collection.objects.link(obj)
    if lodgen_utils.create_bounding_box(context, source, obj) is None:
        remove_existing(obj)
        raise RuntimeError("%s has no geometry to put a box around" % source.name)

    host.set_lod(obj, lod_type, dayz_lod.SPECIAL_RES.get(lod_type, 0.0), props)
    add_component01(obj)
    return obj


def simplified_copy(context, source, collection, name, lod_type, ratio=0.30):
    """The real silhouette of the model with about 70 % of the detail removed, split into components."""

    obj = source.copy()
    obj.data = source.data.copy()
    obj.parent = None
    obj.matrix_world = source.matrix_world.copy()
    collection.objects.link(obj)
    obj.name = name
    for key in [key for key in obj.keys() if key.startswith('dayz_') or key.startswith('dmt_')]:
        del obj[key]

    # Only the shape: no inherited selections, materials, masses or modifiers that need other objects
    for group in list(obj.vertex_groups):
        obj.vertex_groups.remove(group)
    for attribute in ('p3d_mass', 'a3ob_mass', 'p3d_corner_normal'):
        if obj.data.attributes.get(attribute) is not None:
            obj.data.attributes.remove(obj.data.attributes[attribute])
    obj.data.materials.clear()

    depsgraph = context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = bpy.data.meshes.new_from_object(evaluated, depsgraph=depsgraph)
    old = obj.data
    obj.data = mesh
    obj.modifiers.clear()
    if old.users == 0:
        bpy.data.meshes.remove(old)

    if len(obj.data.polygons) > 12 and ratio < 0.999:
        # A collapse that opens a closed model (simple boxes collapse into flaps) lets bullets and sight
        # through: then a milder ratio is tried, and at worst the shape stays as it is
        was_closed = mesh_closed_info(obj)[0]
        for attempt in (ratio, 0.5, 0.75):
            if attempt < ratio:
                continue
            modifier = obj.modifiers.new('DZOB simplify', 'DECIMATE')
            modifier.decimate_type = 'COLLAPSE'
            modifier.ratio = attempt
            modifier.use_collapse_triangulate = False
            depsgraph = context.evaluated_depsgraph_get()
            simplified = bpy.data.meshes.new_from_object(obj.evaluated_get(depsgraph), depsgraph=depsgraph)
            obj.modifiers.clear()
            if was_closed and not _mesh_closed(simplified):
                bpy.data.meshes.remove(simplified)
                continue
            old = obj.data
            obj.data = simplified
            if old.users == 0:
                bpy.data.meshes.remove(old)
            break

    # The exporters take quads at most
    if any(len(polygon.vertices) > 4 for polygon in obj.data.polygons):
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bmesh.ops.triangulate(bm, faces=[face for face in bm.faces if len(face.verts) > 4])
        bm.to_mesh(obj.data)
        bm.free()

    host.set_lod(obj, lod_type, dayz_lod.SPECIAL_RES.get(lod_type, 0.0))
    rebuild_components(obj)
    return obj


def hull_lod(context, source, collection, name, lod_type, quality=10):
    """One convex shell around the whole model (the hull of DZOB's Auto LODs Generator), Component01.
    quality 1-10: below 10 the hull is thinned and hulled again, so it stays convex with fewer points."""

    from ..utilities.lodgen import fire_geometry as lodgen_fire

    obj = simplified_copy(context, source, collection, name, lod_type, ratio=1.0)
    lodgen_fire._build_convex_hull(obj)
    ratio = max(0.1, min(int(quality), 10) / 10.0)
    if ratio < 1.0 and len(obj.data.polygons) > 12:
        modifier = obj.modifiers.new('DZOB hull quality', 'DECIMATE')
        modifier.ratio = ratio
        lodgen_fire._apply_modifiers(context, obj)
        lodgen_fire._build_convex_hull(obj)
    if not obj.data.polygons:
        remove_existing(obj)
        raise RuntimeError("%s is too flat for a convex hull: use Box or Model Shape" % source.name)

    clear_components(obj)
    add_component01(obj)
    return obj


# ------------------------------------------------------------------------- P3D LOD -> object

def create_lod_object(lod, collection, name):
    """Blender object of a fit.p3d LOD (template LODs of the vanilla library): points, faces, materials,
    named selections, properties and masses."""

    from . import p3d as P
    from . import materials

    verts = [to_bl(point) for point in lod.points]
    faces = [list(face.vertices) for face in lod.faces]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    lod_type = P.lod_type(lod.resolution)
    host.set_lod(obj, lod_type, dayz_lod.SPECIAL_RES.get(lod_type, lod.resolution), list(lod.properties))

    slots = {}
    for index, face in enumerate(lod.faces):
        key = (face.texture or '', face.material or '')
        if not any(key):
            continue
        if key not in slots:
            mesh.materials.append(materials.unique_material(*key))
            slots[key] = len(mesh.materials) - 1
        mesh.polygons[index].material_index = slots[key]

    if lod.point_flags and any(lod.point_flags):
        attribute = mesh.attributes.new('p3d_point_flags', 'INT', 'POINT')
        attribute.data.foreach_set('value', [int(value) for value in lod.point_flags[:len(verts)]] + [0] * max(0, len(verts) - len(lod.point_flags)))
    if lod.faces and any(face.flags for face in lod.faces):
        attribute = mesh.attributes.new('p3d_face_flags', 'INT', 'FACE')
        attribute.data.foreach_set('value', [int(face.flags) for face in lod.faces])
    if lod.mass is not None and len(lod.mass) == len(verts):
        attribute = mesh.attributes.new('a3ob_mass', 'FLOAT', 'POINT')
        attribute.data.foreach_set('value', [float(value) for value in lod.mass])

    sharp = {tuple(sorted(edge)) for edge in lod.sharp_edges}
    if sharp:
        for edge in mesh.edges:
            if tuple(sorted(edge.vertices)) in sharp:
                edge.use_edge_sharp = True

    for selection in lod.selections:
        group = obj.vertex_groups.new(name=selection.name)
        by_weight = {}
        for index, value in enumerate(selection.point_weights[:len(verts)]):
            if value:
                by_weight.setdefault(value, []).append(index)
        for value, indices in by_weight.items():
            group.add(indices, weight_decode(value), 'REPLACE')

    return obj


# --------------------------------------------------------------------------------- templates

def template_path(mode):
    """P3D of the Infected or Weapon template, built by the vanilla library. Raises a readable error
    telling the user to build it when it is missing."""

    from . import library

    key, label = TEMPLATE_LIBRARY[mode]
    library.load_builders()
    builder = library.BUILDERS.get(key)
    if builder is None:
        raise library.LibraryMissing("The %s are not available: the vanilla library has no \"%s\" part in this version of the add-on" % (label, key))

    library.require(key)
    name = next((item for item in builder.outputs if item.lower().endswith('.p3d')), None)
    if name is None:
        raise library.LibraryMissing("The vanilla library part \"%s\" does not write a P3D" % builder.label)

    path = library.path(name)
    if not os.path.isfile(path):
        raise library.LibraryMissing("%s is missing: rebuild \"%s\" in the DayZ tab > Paths & Vanilla Library" % (path, builder.label))

    return path


_TEMPLATES = {}


def _template(mode):
    from . import p3d as P

    path = template_path(mode)
    stamp = os.path.getmtime(path)
    cached = _TEMPLATES.get(path)
    if cached and cached[0] == stamp:
        return cached[1], cached[2]

    model = P.read_p3d(utils_long(path))
    reference = _reference_bounds(model, path)
    _TEMPLATES[path] = (stamp, model, reference)
    return model, reference


def utils_long(path):
    from ..utilities import generic as utils
    return utils.long_path(path)


def _points_bounds(points):
    if not points:
        return None
    return (Vector((min(p[0] for p in points), min(p[1] for p in points), min(p[2] for p in points))),
            Vector((max(p[0] for p in points), max(p[1] for p in points), max(p[2] for p in points))))


def _reference_bounds(model, path):
    """Bounds (Blender axes) of the vanilla model the template came from. Every special LOD of a template
    is fitted through the same bounds, so Memory, Geometry, View and Fire stay aligned with each other.

    Taken from a JSON written next to the P3D ({"reference_min": [x, y, z], "reference_max": [...]},
    Blender axes), else from the most detailed visual LOD of the P3D without its proxy points, else
    from its Geometry."""

    import json
    from . import p3d as P

    sidecar = os.path.splitext(path)[0] + ".json"
    if os.path.isfile(sidecar):
        try:
            with open(utils_long(sidecar), encoding="utf8") as file:
                data = json.load(file)
            return Vector(data["reference_min"]), Vector(data["reference_max"])
        except Exception as error:
            print("DZOB: template reference bounds not read from %s: %s" % (sidecar, error))

    def without_proxies(lod):
        proxy = set()
        for selection in lod.selections:
            if selection.name.lower().startswith('proxy:'):
                proxy.update(index for index, value in enumerate(selection.point_weights) if value)
        return [to_bl(point) for index, point in enumerate(lod.points) if index not in proxy]

    visual = sorted((lod for lod in model.lods if P.lod_type(lod.resolution) == 'RESOLUTION'), key=lambda lod: lod.resolution)
    for lod in visual + [lod for lod in model.lods if P.lod_type(lod.resolution) == 'GEOMETRY']:
        bounds = _points_bounds(without_proxies(lod))
        if bounds:
            return bounds

    return None


def fit_to_source(obj, source, reference):
    """Stretch a template LOD from the reference bounds onto the bounds of the source mesh (per axis),
    keeping every selection. With no reference, the LOD's own bounds are used."""

    if not obj.data.vertices or not source.data.vertices:
        return obj

    if reference is None:
        reference = local_bounds(obj)
    tmin, tmax = reference
    smin, smax = local_bounds(source)
    td = tmax - tmin
    sd = smax - smin
    for vertex in obj.data.vertices:
        co = vertex.co.copy()
        out = Vector((0.0, 0.0, 0.0))
        for axis in range(3):
            if abs(td[axis]) < 1e-8:
                out[axis] = (smin[axis] + smax[axis]) * 0.5
            else:
                out[axis] = smin[axis] + (co[axis] - tmin[axis]) / td[axis] * sd[axis]
        vertex.co = out

    obj.data.update()
    obj.matrix_world = source.matrix_world.copy()
    return obj


def template_lod(mode, lod_type, source, collection, name=None):
    """A special LOD of the Infected or Weapon template, fitted to the source. Weapon templates keep their
    proxies as they are: Object Builder stops showing the following LODs when they are stripped."""

    from . import p3d as P

    model, reference = _template(mode)
    lod = next((item for item in model.lods if P.lod_type(item.resolution) == lod_type), None)
    if lod is None:
        raise RuntimeError("The %s template has no %s LOD" % (mode.title(), lod_type.replace('_', ' ').title()))

    obj = create_lod_object(lod, collection, name or "%s [%s]" % (lod_type.replace('_', ' ').title(), mode.title()))
    fit_to_source(obj, source, reference)
    obj['dayz_%s_template' % mode.lower()] = True
    obj['dayz_generated_source'] = source.name
    if mode == 'WEAPON':
        obj['dayz_ignore_proxies'] = True
    return obj


# ----------------------------------------------------------------------------- animals

def animal_geometry(source, collection):
    """Animal Geometry as in the vanilla animal models: one closed collision box with Component01 and
    the numbered selections 1a-34a (empty, to be weighted by hand)."""

    lo, hi = local_bounds(source)
    if lo is None:
        raise RuntimeError("The model has no usable geometry")

    verts, faces = dayz_lod.box_mesh_from_points([lo, hi])
    obj = create_generated_lod("Geometry [Animal]", 'GEOMETRY', verts, faces, collection)
    obj.matrix_world = source.matrix_world.copy()
    add_component01(obj)
    for index in range(1, 35):
        name = "%da" % index
        if obj.vertex_groups.get(name) is None:
            obj.vertex_groups.new(name=name)
    obj['dayz_animal_template'] = True
    obj['dayz_generated_source'] = source.name
    return obj


def animal_memory(source, collection, forward_axis='X+'):
    """Animal Memory: aimpoint, camera, head, pilot, spine2."""

    lo, hi = local_bounds(source)
    if lo is None:
        raise RuntimeError("The model has no vertices")

    points = dayz_lod.animal_memory_points(lo, hi, forward_axis)
    names = ['aimpoint', 'camera', 'head', 'pilot', 'spine2']
    obj = create_generated_lod("Memory [Animal]", 'MEMORY', [points[name] for name in names], [], collection)
    obj.matrix_world = source.matrix_world.copy()
    for index, name in enumerate(names):
        obj.vertex_groups.new(name=name).add([index], 1.0, 'REPLACE')
    obj['dayz_animal_template'] = True
    obj['dayz_generated_source'] = source.name
    return obj


# --------------------------------------------------------------------------------- generators

def generate_geometry(context, mode, shape, total_mass, quality=10):
    """Geometry LOD. mode: 'OBJECT', 'INFECTED', 'ANIMAL', 'WEAPON'; shape: 'BOX', 'MODEL' or 'HULL'
    (quality 1-10 thins the hull).
    Returns (object, what was made, note). An existing Geometry is kept for plain objects and
    replaced for the template modes, as DMT did."""

    existing = dayz_lod.find_existing_lod(context.scene, lod_type_name='GEOMETRY')
    source = resolve_source(context, exclude=existing)
    if source is None:
        raise RuntimeError("Select the visual mesh the Geometry is made from")

    if existing is not None:
        if mode in ('INFECTED', 'ANIMAL'):
            remove_existing(existing)
        else:
            return existing, None, "A Geometry LOD already exists (%s), nothing new was made. Delete it to make a new one" % existing.name

    collection = target_collection(context, source)
    if mode == 'ANIMAL':
        obj = animal_geometry(source, collection)
        label = "animal collision box (Component01 + 1a-34a)"
    elif mode == 'WEAPON':
        obj = template_lod('WEAPON', 'GEOMETRY', source, collection, "Geometry [Weapon]")
        label = "weapon template (proxies ignored)"
    elif mode == 'INFECTED':
        obj = template_lod('INFECTED', 'GEOMETRY', source, collection, "Geometry [Infected]")
        label = "infected template (class=man, 1a-34a / 1c-8c)"
    elif shape == 'HULL':
        obj = hull_lod(context, source, collection, "Geometry", 'GEOMETRY', quality)
        label = "convex hull of the model"
    elif shape == 'MODEL':
        obj = simplified_copy(context, source, collection, "Geometry", 'GEOMETRY')
        label = "simplified shape of the model"
    else:
        obj = box_lod(context, source, collection, "Geometry", 'GEOMETRY')
        label = "simple box"

    apply_mass(obj, total_mass)
    add_properties(obj, GEOMETRY_PROPS.get(mode, DEFAULT_GEOMETRY_PROPS))
    obj['dayz_generated_source'] = source.name
    return obj, label, ""


def generate_special(context, target, mode, shape, settings):
    """View or Fire Geometry (target 'VIEW_GEOMETRY' / 'FIRE_GEOMETRY'); an existing one is replaced.
    settings: the collision settings (mass, closed check, fire material). Returns (object, message, closed)."""

    from . import materials

    label = "View Geometry" if target == 'VIEW_GEOMETRY' else "Fire Geometry"
    existing = dayz_lod.find_existing_lod(context.scene, lod_type_name=target)
    source = resolve_source(context, exclude=existing)
    if source is None:
        raise RuntimeError("No source mesh found: select the original model or the visual LOD 0")
    if existing is not None:
        remove_existing(existing)

    collection = target_collection(context, source)
    template = mode if (shape == 'MODEL' and mode in TEMPLATE_LIBRARY) else None
    if shape == 'BOX':
        obj = box_lod(context, source, collection, label, target)
        shape_label = "simple box"
    elif shape == 'HULL':
        obj = hull_lod(context, source, collection, label, target, getattr(settings, "hull_quality", 10))
        shape_label = "convex hull of the model"
    elif template:
        obj = template_lod(template, target, source, collection, "%s [%s]" % (label, template.title()))
        shape_label = "%s template fitted to the model" % template.title()
    else:
        obj = simplified_copy(context, source, collection, label, target)
        shape_label = "simplified shape of the model"

    obj['dayz_generated_source'] = source.name
    obj['dayz_generated_shape_mode'] = shape
    components = component_count(obj) if (template or shape == 'HULL') else rebuild_components(obj)
    if settings.add_mass_special:
        apply_mass(obj, settings.total_mass)

    closed = True
    nonmanifold = 0
    if settings.check_closed:
        closed, boundary, nonmanifold, loose = mesh_closed_info(obj)
        obj['dayz_mesh_closed'] = bool(closed)
        obj['dayz_boundary_edges'] = int(boundary)
        obj['dayz_nonmanifold_edges'] = int(nonmanifold)
        obj['dayz_loose_edges'] = int(loose)
    status = "closed mesh" if closed else "OPEN mesh (%d problem edges)" % nonmanifold

    if target == 'FIRE_GEOMETRY':
        rvmat = materials.selected_fire_rvmat(settings)
        material = materials.selected_fire_material(settings)
        obj.data.materials.clear()
        obj.data.materials.append(material)
        for polygon in obj.data.polygons:
            polygon.material_index = 0
        obj['dayz_fire_rvmat'] = rvmat
        message = "Fire Geometry: %s, %d component(s), %s, material %s" % (shape_label, components, status, rvmat or material.name)
    else:
        obj.data.materials.clear()
        message = "View Geometry: %s, %d component(s), %s" % (shape_label, components, status)

    return obj, message, closed


def generate_memory(context, mode, forward_axis='X+', points=None):
    """Memory LOD. Returns (object, message). An existing Memory is kept.
    points: which standard points a plain object gets (invview_point, bounding_box_points,
    radius_point, center_point attributes, as on Scene.dzob_memory_lod); all of them when None."""

    existing = dayz_lod.find_existing_lod(context.scene, lod_type_name='MEMORY')
    if existing is not None:
        return existing, "A Memory LOD already exists (%s), nothing new was made" % existing.name

    source = resolve_source(context)
    if source is None:
        raise RuntimeError("Select the visual mesh the Memory is made for")

    collection = target_collection(context, source)
    if mode == 'WEAPON':
        obj = template_lod('WEAPON', 'MEMORY', source, collection, "Memory [Weapon]")
        found = [name for name in WEAPON_MEMORY if obj.vertex_groups.get(name)]
        return obj, "Weapon Memory made: " + ", ".join(found)
    if mode == 'ANIMAL':
        obj = animal_memory(source, collection, forward_axis)
        return obj, "Animal Memory made: aimpoint, camera, head, pilot, spine2"
    if mode == 'INFECTED':
        obj = template_lod('INFECTED', 'MEMORY', source, collection, "Memory [Infected]")
        return obj, "Infected Memory made: %d points, %d named selections" % (len(obj.data.vertices), len(obj.vertex_groups))

    # The standard points of DZOB's LOD generator (invview along the thinnest axis, bounding box,
    # ce_center, ce_radius), plus DMT's throwingimpulseposition in the middle
    from types import SimpleNamespace
    from ..utilities.lodgen import memory as lodgen_memory

    options = SimpleNamespace(**{name: bool(getattr(points, name, True)) for name in ('invview_point', 'bounding_box_points', 'radius_point', 'center_point')})
    obj = lodgen_memory._create_memory_points(source, options)
    if obj is None:
        raise RuntimeError("No Memory points could be made")
    collection.objects.link(obj)
    center = None
    group = obj.vertex_groups.get('ce_center')
    for vertex in obj.data.vertices:
        if group and any(item.group == group.index for item in vertex.groups):
            center = vertex.co.copy()
    if center is not None:
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bm.verts.new(center)
        bm.to_mesh(obj.data)
        bm.free()
        obj.vertex_groups.new(name='throwingimpulseposition').add([len(obj.data.vertices) - 1], 1.0, 'REPLACE')
    host.set_lod(obj, 'MEMORY', dayz_lod.SPECIAL_RES['MEMORY'])
    obj.name = "Memory"
    names = sorted(group.name for group in obj.vertex_groups)
    return obj, "Memory made: " + ", ".join(names)


def generate_landcontact(context):
    """LandContact: four points under the corners of the model, where it touches the ground."""

    existing = dayz_lod.find_existing_lod(context.scene, lod_type_name='LANDCONTACT')
    if existing is not None:
        return existing, "A LandContact LOD already exists (%s), nothing new was made" % existing.name

    source = resolve_source(context)
    if source is None:
        raise RuntimeError("Select the visual mesh first")

    points = [source.matrix_world @ vertex.co for vertex in source.data.vertices]
    min_x = min(p.x for p in points)
    max_x = max(p.x for p in points)
    min_y = min(p.y for p in points)
    max_y = max(p.y for p in points)
    height = min(p.z for p in points)
    verts = [(min_x, min_y, height), (max_x, min_y, height), (max_x, max_y, height), (min_x, max_y, height)]
    obj = create_generated_lod("LandContact", 'LANDCONTACT', verts, [], target_collection(context, source))
    obj['dayz_generated_source'] = source.name
    return obj, "LandContact made: 4 points under the corners of %s" % source.name


def generate_visual_lods(context, source, levels):
    """Visual LODs 0-5 as decimated copies of source (100, 80, 60, 40, 25, 12 % of the detail).
    levels: the LOD numbers to make. A level that already exists is never made again.
    Returns (made, skipped)."""

    made = []
    skipped = []
    collection = target_collection(context, source)
    for index, ratio in enumerate(VISUAL_LEVELS):
        if index not in levels:
            continue
        if dayz_lod.find_existing_lod(context.scene, level=index) or dayz_lod.find_existing_lod(context.scene, resolution=float(index)):
            skipped.append(index)
            continue

        obj = source.copy()
        obj.data = source.data.copy()
        collection.objects.link(obj)
        if 'dayz_clothing_import_batch' in obj:
            del obj['dayz_clothing_import_batch']  # a LOD is not another part of the imported model
        obj.name = "LOD %d" % index
        obj['dayz_generated_visual_lod'] = True
        obj['dayz_lod_level'] = index
        host.set_lod(obj, 'RESOLUTION', float(index))
        if ratio < 0.999:
            modifier = obj.modifiers.new('DZOB simplify', 'DECIMATE')
            modifier.ratio = ratio
            try:
                with context.temp_override(object=obj, active_object=obj, selected_objects=[obj], selected_editable_objects=[obj]):
                    bpy.ops.object.modifier_apply(modifier=modifier.name)
            except Exception as error:
                print("DZOB: LOD %d not simplified: %s" % (index, error))
        made.append(obj)

    return made, skipped


def collision_lods(scene):
    """The Geometry, View Geometry and Fire Geometry LOD objects of the scene."""

    return [obj for obj in scene.objects if host.lod_type_of(obj) in ('GEOMETRY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY')]


__all__ = ('generate_geometry', 'generate_special', 'generate_memory', 'generate_landcontact', 'generate_visual_lods',
           'apply_mass', 'mesh_closed_info', 'open_faces', 'rebuild_components', 'resolve_source', 'create_lod_object',
           'template_lod', 'template_path', 'collision_lods')
