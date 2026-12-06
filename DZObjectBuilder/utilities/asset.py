# The asset pipeline on the Blender side: bring any downloaded model in, turn it into a visual LOD,
# find the LODs that make up the asset, and check them before export.
#
# Import, archive handling, texture relinking and the unit fix are ported from DayZ Model Tools
# (MIT), see data/CREDITS.md. Extraction is hardened: every archive type is checked for entries
# that would land outside the target folder, not only zip.


import os
import re
import shutil
import subprocess
import tempfile
import zipfile

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import data
from . import configgen
from .validator import Validator


MODEL_EXTENSIONS = (".fbx", ".glb", ".gltf", ".obj", ".dae", ".3ds", ".blend", ".abc", ".usd", ".usda",
                    ".usdc", ".usdz", ".x3d", ".wrl", ".ply", ".stl", ".p3d")  # order = preference in an archive
ARCHIVE_EXTENSIONS = (".zip", ".7z", ".rar")
TEXTURE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".tga", ".tif", ".tiff", ".bmp", ".dds", ".exr", ".webp", ".paa")
FILTER_GLOB = ";".join("*" + ext for ext in MODEL_EXTENSIONS + ARCHIVE_EXTENSIONS)

# Binarize stores a vertex once per distinct position + normal + UV, and refuses a LOD above this.
BINARIZE_VERTEX_LIMIT = 65535


class AssetError(RuntimeError):
    pass


# ----------------------------------------------------------------------------
# Archives
# ----------------------------------------------------------------------------

def _inside(root, path):
    root = os.path.realpath(root)
    path = os.path.realpath(path)
    return path == root or path.startswith(root + os.sep)


def extract_zip(path, dest):
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")
            target = os.path.join(dest, name)
            if not _inside(dest, target):
                continue  # an entry pointing outside the folder is skipped

            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue

            os.makedirs(os.path.dirname(target), exist_ok=True)
            with archive.open(info) as source, open(target, "wb") as out:
                shutil.copyfileobj(source, out)


def _external_extractor():
    for name in ("7z", "7za", "7zz", "bsdtar"):
        found = shutil.which(name)
        if found:
            return found

    for path in (r"C:\Program Files\7-Zip\7z.exe", r"C:\Program Files (x86)\7-Zip\7z.exe"):
        if os.path.isfile(path):
            return path

    if os.name == "nt":
        tar = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "tar.exe")  # libarchive
        if os.path.isfile(tar):
            return tar

    return ""


def check_extracted(dest):
    """Remove links and anything that resolved outside dest. Returns how many entries were removed."""

    removed = 0
    for root, dirs, files in os.walk(dest):
        for name in dirs + files:
            path = os.path.join(root, name)
            if os.path.islink(path) or not _inside(dest, path):
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    os.remove(path)
                removed += 1

    return removed


def extract_archive(path, depth=0):
    """Unpack into a fresh temporary folder, then archives found inside it (two levels)."""

    base = os.path.splitext(os.path.basename(path))[0]
    dest = tempfile.mkdtemp(prefix="dzob_%s_" % re.sub(r"[^A-Za-z0-9_-]", "_", base)[:40])

    if path.lower().endswith(".zip"):
        extract_zip(path, dest)
    else:
        tool = _external_extractor()
        if not tool:
            raise AssetError("Unpacking %s needs 7-Zip (or bsdtar). Install it or unpack the archive by hand" % os.path.splitext(path)[1])

        if os.path.basename(tool).lower().startswith(("bsdtar", "tar")):
            command = [tool, "-xf", path, "-C", dest]
        else:
            command = [tool, "x", "-y", "-snl-", "-o" + dest, path]

        result = subprocess.run(command, capture_output=True, text=True, errors="replace")
        if result.returncode != 0:
            raise AssetError("The archive could not be unpacked: %s" % (result.stderr or result.stdout).strip()[-300:])

        check_extracted(dest)

    if depth < 2:
        for root, _dirs, files in os.walk(dest):
            for name in files:
                if name.lower().endswith(ARCHIVE_EXTENSIONS):
                    try:
                        inner = extract_archive(os.path.join(root, name), depth + 1)
                        shutil.move(inner, os.path.join(root, os.path.splitext(name)[0] + "_extracted"))
                    except (AssetError, OSError, zipfile.BadZipFile):
                        pass

    return dest


def pick_model(folder):
    """The model file of a folder tree: the preferred format first, then the biggest file."""

    found = []
    for root, _dirs, files in os.walk(folder):
        if "__MACOSX" in root:
            continue

        for name in files:
            ext = os.path.splitext(name)[1].lower()
            if ext in MODEL_EXTENSIONS:
                path = os.path.join(root, name)
                found.append((MODEL_EXTENSIONS.index(ext), -os.path.getsize(path), path))

    if not found:
        raise AssetError("There is no model in the archive")

    return sorted(found)[0][2]


# ----------------------------------------------------------------------------
# Import
# ----------------------------------------------------------------------------

def _require(operator_path, message):
    group, name = operator_path.split(".")
    ops = getattr(bpy.ops, group)
    if not hasattr(ops, name):
        raise AssetError(message)

    return getattr(ops, name)


def _import_blend(path):
    with bpy.data.libraries.load(path, link=False) as (src, dst):
        dst.objects = list(src.objects)

    for obj in dst.objects:
        if obj is not None and obj.name not in bpy.context.scene.collection.objects:
            bpy.context.scene.collection.objects.link(obj)


def _run_importer(path):
    ext = os.path.splitext(path)[1].lower()
    blender = "%d.%d" % bpy.app.version[:2]

    if ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=path)
    elif ext in (".gltf", ".glb"):
        bpy.ops.import_scene.gltf(filepath=path)
    elif ext == ".dae":
        _require("wm.collada_import", "Blender %s cannot import Collada (.dae) any more. Convert the model to FBX or glTF" % blender)(filepath=path)
    elif ext == ".3ds":
        _require("import_scene.max3ds", "Importing .3ds needs the \"Autodesk 3DS format\" extension")(filepath=path)
    elif ext in (".x3d", ".wrl"):
        _require("import_scene.x3d", "Importing X3D/VRML needs the \"Web3D X3D/VRML2 format\" extension")(filepath=path)
    elif ext == ".stl":
        bpy.ops.wm.stl_import(filepath=path)
    elif ext == ".ply":
        bpy.ops.wm.ply_import(filepath=path)
    elif ext == ".abc":
        bpy.ops.wm.alembic_import(filepath=path, as_background_job=False)
    elif ext in (".usd", ".usda", ".usdc", ".usdz"):
        bpy.ops.wm.usd_import(filepath=path)
    elif ext == ".blend":
        _import_blend(path)
    elif ext == ".p3d":
        bpy.ops.dzob.import_p3d(filepath=path)
    else:
        raise AssetError("Unsupported file type %s" % ext)


def relink_textures(images, folder):
    """Images whose stored path does not exist (the author's own disk) are found by name under folder."""

    index = {}
    for root, _dirs, files in os.walk(folder):
        for name in files:
            if os.path.splitext(name)[1].lower() in TEXTURE_EXTENSIONS:
                index.setdefault(name.lower(), os.path.join(root, name))
                index.setdefault(os.path.splitext(name)[0].lower(), os.path.join(root, name))

    fixed = 0
    for image in images:
        if image.source != 'FILE' or image.packed_file:
            continue

        path = bpy.path.abspath(image.filepath) if image.filepath else ""
        if path and os.path.isfile(path):
            continue

        name = os.path.basename(path.replace("\\", "/")).lower() or image.name.lower()
        found = index.get(name) or index.get(os.path.splitext(name)[0])
        if found:
            image.filepath = found
            fixed += 1
            try:
                image.reload()
            except RuntimeError:
                pass

    return fixed


def world_bounds(objects):
    low = Vector((1e18,) * 3)
    high = -low
    for obj in objects:
        if obj.type != 'MESH' or not obj.data.vertices:
            continue

        for corner in obj.bound_box:
            point = obj.matrix_world @ Vector(corner)
            low = Vector(map(min, low, point))
            high = Vector(map(max, high, point))

    if high.x < low.x:
        return None

    return low, high


def _root_objects(objects):
    return [obj for obj in objects if obj.parent is None or obj.parent not in objects]


def fix_units(context, objects):
    """A whole model under 2 cm came with a wrong unit claim: scale it by 100 (at most twice)."""

    bounds = world_bounds(objects)
    if not bounds:
        return 1.0

    size = max(bounds[1] - bounds[0])
    factor = 1.0
    while 0 < size * factor < 0.02 and factor < 1e4:
        factor *= 100.0

    if factor != 1.0:
        scale = Matrix.Scale(factor, 4)
        for obj in _root_objects(objects):
            obj.matrix_world = scale @ obj.matrix_world
        context.view_layer.update()

    return factor


def place_on_ground(context, objects):
    """Center the footprint on the origin with the bottom on z = 0. Returns the offset."""

    context.view_layer.update()
    bounds = world_bounds(objects)
    if not bounds:
        return Vector()

    low, high = bounds
    middle = (low + high) * 0.5
    offset = Vector((-middle.x, -middle.y, -low.z))
    if offset.length < 1e-5:
        return offset

    move = Matrix.Translation(offset)
    for obj in _root_objects(objects):
        obj.matrix_world = move @ obj.matrix_world
    context.view_layer.update()

    return offset


def import_model(context, path):
    """Import a model or an archive with one. Returns (new objects, notes)."""

    notes = []
    search = None
    if path.lower().endswith(ARCHIVE_EXTENSIONS):
        search = extract_archive(path)
        path = pick_model(search)
        notes.append("From the archive: %s" % os.path.relpath(path, search))

    if not os.path.isfile(path):
        raise AssetError("The file does not exist: %s" % path)

    if context.object and context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

    objects_before = set(bpy.data.objects)
    images_before = set(bpy.data.images)
    _run_importer(path)
    new = [obj for obj in bpy.data.objects if obj not in objects_before]

    folder = os.path.dirname(os.path.abspath(path))
    if os.path.basename(folder).lower() in ("source", "sources", "model", "models", "mesh", "meshes", "fbx", "obj"):
        folder = os.path.dirname(folder)  # Sketchfab layout: source/ and textures/ side by side

    fixed = relink_textures(set(bpy.data.images) - images_before, search or folder)
    if fixed:
        notes.append("%d texture(s) found by name" % fixed)

    factor = fix_units(context, new)
    if factor != 1.0:
        notes.append("The model was tiny (wrong units), scaled up %d times" % factor)

    return new, notes


# ----------------------------------------------------------------------------
# Preparing the visual LOD
# ----------------------------------------------------------------------------

def fix_closed_normals(bm):
    """Point the normals of closed parts outward. Open surfaces (glass panes, foliage, decals) keep
    the author's direction. Returns the number of flipped faces."""

    seen = set()
    flipped = 0
    for face in bm.faces:
        if face in seen:
            continue

        part = []
        stack = [face]
        seen.add(face)
        while stack:
            current = stack.pop()
            part.append(current)
            for edge in current.edges:
                for other in edge.link_faces:
                    if other not in seen:
                        seen.add(other)
                        stack.append(other)

        if len(part) < 4:
            continue

        edges = {edge for item in part for edge in item.edges}
        if any(len(edge.link_faces) != 2 for edge in edges):
            continue

        before = [item.normal.copy() for item in part]
        bmesh.ops.recalc_face_normals(bm, faces=part)
        flipped += sum(1 for item, normal in zip(part, before) if item.normal.dot(normal) < 0)

    return flipped


def make_visual_lod(context, objects, name, fix_normals=True):
    """Join the mesh objects into one object marked as the first visual LOD (resolution 1).

    The sources are left untouched and hidden: the LOD is built from evaluated copies, so modifiers,
    parenting and armature poses are baked in, with transforms applied. Returns (lod, notes)."""

    meshes = [obj for obj in objects if obj.type == 'MESH' and obj.data.polygons]
    if not meshes:
        raise AssetError("There are no meshes with faces among the objects")

    if context.object and context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

    collection = context.collection or context.scene.collection
    depsgraph = context.evaluated_depsgraph_get()
    copies = []
    for obj in meshes:
        evaluated = obj.evaluated_get(depsgraph)
        mesh = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True, depsgraph=depsgraph)
        mesh.transform(obj.matrix_world)
        if obj.matrix_world.determinant() < 0:
            mesh.flip_normals()

        copy = bpy.data.objects.new(name, mesh)
        # The weights stay on the mesh by group index; the names live on the object
        for group in sorted(obj.vertex_groups, key=lambda group: group.index):
            copy.vertex_groups.new(name=group.name)

        collection.objects.link(copy)
        copies.append(copy)

    lod = copies[0]
    if len(copies) > 1:
        with context.temp_override(active_object=lod, object=lod, selected_objects=copies, selected_editable_objects=copies):
            bpy.ops.object.join()

    lod.name = name
    lod.data.name = name

    notes = []
    if fix_normals:
        bm = bmesh.new()
        bm.from_mesh(lod.data)
        flipped = fix_closed_normals(bm)
        if flipped:
            bm.to_mesh(lod.data)
            notes.append("%d inward facing face(s) of closed parts flipped" % flipped)
        bm.free()

    props = lod.a3ob_properties_object
    props.is_a3_lod = True
    props.lod = str(data.LOD.VISUAL)
    props.resolution = 1

    for obj in meshes:
        obj.hide_set(True)

    return lod, notes


# ----------------------------------------------------------------------------
# Finding the asset's LODs
# ----------------------------------------------------------------------------

def asset_lods(scene, collection=None):
    """LOD objects of the asset: of the collection (and its children) when given, else of the scene."""

    if collection is not None:
        objects = collection.all_objects
    else:
        objects = scene.objects

    return [obj for obj in objects if obj.type == 'MESH' and obj.a3ob_properties_object.is_a3_lod
            and not obj.a3ob_properties_object_proxy.is_a3_proxy]


def lods_of_type(lods, lod_type):
    return [obj for obj in lods if int(obj.a3ob_properties_object.lod) == lod_type]


def lod_summary(lods):
    """Counts per kind for the panel: visual, geometry, memory, fire, view, other."""

    summary = {'visual': 0, 'geometry': 0, 'memory': 0, 'fire': 0, 'view': 0, 'other': 0}
    for obj in lods:
        lod = int(obj.a3ob_properties_object.lod)
        if lod == data.LOD.VISUAL:
            summary['visual'] += 1
        elif lod == data.LOD.GEOMETRY:
            summary['geometry'] += 1
        elif lod == data.LOD.MEMORY:
            summary['memory'] += 1
        elif lod == data.LOD.FIRE_GEOMETRY:
            summary['fire'] += 1
        elif lod == data.LOD.VIEW_GEOMETRY:
            summary['view'] += 1
        else:
            summary['other'] += 1

    return summary


def geometry_mass(obj):
    layer = obj.data.attributes.get("a3ob_mass")
    if layer is None or layer.domain != 'POINT' or not len(obj.data.vertices):
        return 0.0

    values = np.zeros(len(obj.data.vertices), dtype=np.float32)
    layer.data.foreach_get("value", values)
    return float(values.sum())


def visual_sections(lods):
    """Named selections of the visual LODs that model.cfg lists as sections (not components, not
    proxies, not bones of a skeleton)."""

    names = set()
    for obj in lods:
        if int(obj.a3ob_properties_object.lod) != data.LOD.VISUAL:
            continue

        for group in obj.vertex_groups:
            name = group.name
            if re.match(r"(?i)^component\d+$", name) or name.lower().startswith("proxy:"):
                continue
            names.add(name)

    return sorted(names)


# ----------------------------------------------------------------------------
# Checks
# ----------------------------------------------------------------------------

def binarized_vertex_count(obj, depsgraph):
    """Vertices of the LOD as binarize counts them: one per distinct position, normal and UV."""

    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        count = len(mesh.loops)
        if not count:
            return 0

        vertex = np.zeros(count, np.int64)
        mesh.loops.foreach_get("vertex_index", vertex)
        normals = np.zeros(count * 3, np.float32)
        mesh.corner_normals.foreach_get("vector", normals)
        columns = [vertex[:, None].astype(np.float64), np.round(normals.reshape(-1, 3), 3)]

        uv = mesh.uv_layers.active
        if uv:
            coords = np.zeros(count * 2, np.float32)
            uv.data.foreach_get("uv", coords)
            columns.append(np.round(coords.reshape(-1, 2), 5))

        return int(len(np.unique(np.hstack(columns), axis=0)))
    finally:
        evaluated.to_mesh_clear()


class CollectingLogger():
    """Stands in for ProcessLogger and keeps the validator's messages."""

    def __init__(self):
        self.lines = []

    def start_subproc(self, message=""):
        pass

    def end_subproc(self, showtime=False):
        pass

    def step(self, message):
        self.lines.append(message)


class Report():
    def __init__(self):
        self.lines = []  # (level, text, object name)

    def add(self, level, text, obj=""):
        self.lines.append((level, text, obj))

    def ok(self, text, obj=""):
        self.add('OK', text, obj)

    def info(self, text, obj=""):
        self.add('INFO', text, obj)

    def warning(self, text, obj=""):
        self.add('WARNING', text, obj)

    def error(self, text, obj=""):
        self.add('ERROR', text, obj)

    @property
    def errors(self):
        return sum(1 for level, _text, _obj in self.lines if level == 'ERROR')

    @property
    def warnings(self):
        return sum(1 for level, _text, _obj in self.lines if level == 'WARNING')


def _named_property(obj, name):
    for prop in obj.a3ob_properties_object.properties:
        if prop.name.lower() == name:
            return prop.value.lower()

    return None


def check_model(context, lods, spec, report, label=""):
    """Rules for one exported model (a set of LODs). label tells models apart in the report."""

    prefix = (label + ": ") if label else ""
    typ = spec.asset_type
    depsgraph = context.evaluated_depsgraph_get()

    visuals = lods_of_type(lods, data.LOD.VISUAL)
    geometries = lods_of_type(lods, data.LOD.GEOMETRY)
    memories = lods_of_type(lods, data.LOD.MEMORY)
    fires = lods_of_type(lods, data.LOD.FIRE_GEOMETRY)
    views = lods_of_type(lods, data.LOD.VIEW_GEOMETRY)
    worn_clothing = typ == 'CLOTHING' and label == "Worn"

    if not visuals:
        report.error(prefix + "no visual (resolution) LOD")
    else:
        report.ok(prefix + "%d visual LOD(s)" % len(visuals))

    # Duplicate signatures make the export fail
    seen = {}
    for obj in lods:
        props = obj.a3ob_properties_object
        key = (props.lod, props.resolution if int(props.lod) == data.LOD.VISUAL else 0)
        if key in seen:
            report.error(prefix + "%s and %s are the same LOD" % (seen[key].name, obj.name), obj.name)
        else:
            seen[key] = obj

    for obj in visuals:
        count = binarized_vertex_count(obj, depsgraph)
        if count > BINARIZE_VERTEX_LIMIT:
            report.error(prefix + "%s has %d vertices as binarize counts them, the limit is %d. Split it into proxies" % (obj.name, count, BINARIZE_VERTEX_LIMIT), obj.name)
        elif count > BINARIZE_VERTEX_LIMIT * 0.9:
            report.warning(prefix + "%s has %d binarized vertices, close to the limit of %d" % (obj.name, count, BINARIZE_VERTEX_LIMIT), obj.name)

        unset = [slot.material.name for slot in obj.material_slots if slot.material
                 and not slot.material.a3ob_properties_material.texture_path
                 and slot.material.a3ob_properties_material.texture_type == 'TEX']
        if unset:
            report.warning(prefix + "%s: material(s) without a texture: %s" % (obj.name, ", ".join(unset[:4])), obj.name)

        if not obj.data.uv_layers:
            report.error(prefix + "%s has no UV map" % obj.name, obj.name)

    needs_geometry = not worn_clothing
    if needs_geometry:
        if not geometries:
            report.error(prefix + "no Geometry LOD: the object has no collision and cannot be picked up")
        for obj in geometries:
            mass = geometry_mass(obj)
            if mass <= 0 and typ != 'BUILDING' and typ != 'PROP':
                report.error(prefix + "%s has no mass" % obj.name, obj.name)

            components = [g for g in obj.vertex_groups if re.match(r"(?i)^component\d+$", g.name)]
            if not components:
                report.warning(prefix + "%s has no ComponentXX selections (export generates them)" % obj.name, obj.name)

            if typ in ('BUILDING', 'PROP') and _named_property(obj, "class") is None:
                report.warning(prefix + "%s has no class named property (class=house for buildings)" % obj.name, obj.name)

        if typ in ('ITEM', 'CONTAINER', 'CLOTHING') and not fires:
            report.warning(prefix + "no Fire Geometry LOD: bullets pass through the object")
        if typ in ('BUILDING', 'PROP') and not views:
            report.warning(prefix + "no View Geometry LOD: AI sees through the object")

    if not memories and not worn_clothing:
        report.warning(prefix + "no Memory LOD (bounding box and inventory view points)")

    if worn_clothing:
        for obj in visuals:
            bones = {bone.lower() for bone, _parent in data.dayz_temporary_skeleton.items()}
            weighted = [g.name for g in obj.vertex_groups if g.name.lower() in bones]
            if not weighted:
                report.error(prefix + "%s has no skin weights for DayzTemporarySkeleton bones" % obj.name, obj.name)

    # The per LOD rules of the LOD validator
    validator = Validator(CollectingLogger())
    validator.setup_lod_specific()
    for obj in lods:
        logger = CollectingLogger()
        validator.logger = logger
        validator.validate_lod(obj, obj.a3ob_properties_object.lod, False, False, True)
        for line in logger.lines:
            if line.startswith("ERROR: "):
                report.error(prefix + "%s: %s" % (obj.name, line[7:]), obj.name)
            elif line.startswith("WARNING: "):
                report.warning(prefix + "%s: %s" % (obj.name, line[9:]), obj.name)


def check_asset(context, project, models, spec):
    """All checks of the pipeline. models: [(label, lods)]."""

    report = Report()
    for problem in configgen.validate(spec):
        report.error(problem)

    if not any(lods for _label, lods in models):
        report.error("The asset has no LOD objects yet")
        return report

    for label, lods in models:
        check_model(context, lods, spec, report, label)

    return report


# ----------------------------------------------------------------------------
# Showing the problem places
# ----------------------------------------------------------------------------

PREVIEW_COLLECTION = "DZOB Check"


def clear_preview():
    collection = bpy.data.collections.get(PREVIEW_COLLECTION)
    if not collection:
        return

    for obj in list(collection.objects):
        mesh = obj.data
        bpy.data.objects.remove(obj)
        if mesh and mesh.users == 0:
            bpy.data.meshes.remove(mesh)

    bpy.data.collections.remove(collection)


def problem_faces(obj):
    """Faces worth highlighting: n-gons, and faces on open edges in collision LODs."""

    groups = []
    mesh = obj.data
    ngons = [poly.index for poly in mesh.polygons if poly.loop_total > 4]
    if ngons:
        groups.append(("n-gons", ngons, (1.0, 0.2, 0.1, 1.0)))

    if int(obj.a3ob_properties_object.lod) in (data.LOD.GEOMETRY, data.LOD.FIRE_GEOMETRY, data.LOD.VIEW_GEOMETRY):
        bm = bmesh.new()
        bm.from_mesh(mesh)
        open_faces = sorted({face.index for edge in bm.edges if len(edge.link_faces) == 1 for face in edge.link_faces})
        bm.free()
        if open_faces:
            groups.append(("open", open_faces, (1.0, 0.8, 0.1, 1.0)))

    return groups


def show_problems(context, objects):
    """Copies of the problem faces drawn in front of the model, in a temporary collection."""

    clear_preview()
    shown = 0
    collection = None
    for obj in objects:
        for label, faces, color in problem_faces(obj):
            if collection is None:
                collection = bpy.data.collections.new(PREVIEW_COLLECTION)
                context.scene.collection.children.link(collection)

            mesh = obj.data
            used = sorted({v for f in faces for v in mesh.polygons[f].vertices})
            remap = {v: i for i, v in enumerate(used)}
            coords = [obj.matrix_world @ mesh.vertices[v].co for v in used]
            preview = bpy.data.meshes.new("DZOB_check_%s_%s" % (obj.name, label))
            preview.from_pydata(coords, [], [[remap[v] for v in mesh.polygons[f].vertices] for f in faces])
            preview.update()

            marker = bpy.data.objects.new("Check: %s %s" % (obj.name, label), preview)
            marker.color = color
            marker.show_in_front = True
            marker.hide_select = True
            collection.objects.link(marker)
            shown += len(faces)

    return shown
