# Ported from DayZ Model Tools (DMT), MIT License, Copyright (c) 2026 the DMT authors.
# See data/CREDITS.md. Adapted for DayZ Object Builder (GPL-3).
"""One import for every source model: picks the importer by file type, opens archives, repairs common breakage.

FBX 7 binary / ASCII, FBX 6 (fbx_compat), OBJ (new and legacy importer), glTF/GLB, Collada DAE, 3DS, X3D/VRML,
STL, PLY, Alembic, USD, .blend, XNALara .mesh.ascii, DayZ .p3d, and ZIP/7Z/RAR archives with any of them inside.
Afterwards: textures missing at the stored path are looked up by name beside the model, and a model imported
absurdly small (a wrong unit claim, e.g. Noesis FBX in metres declared as centimetres) is scaled by 100.
"""
import os
import shutil
import subprocess
import tempfile
import zipfile

import addon_utils
import bpy

from ..utilities import generic as utils

MODEL_EXTS = ('.fbx', '.glb', '.gltf', '.obj', '.dae', '.3ds', '.blend', '.abc', '.usd', '.usda', '.usdc', '.usdz',
              '.x3d', '.wrl', '.ply', '.stl', '.ascii', '.p3d')  # order = preference inside an archive
ARCHIVE_EXTS = ('.zip', '.7z', '.rar')
FILTER_GLOB = ';'.join('*' + e for e in MODEL_EXTS + ARCHIVE_EXTS)
FORMATS_TEXT = 'FBX (7.x binary and ASCII, 6.x), OBJ, glTF/GLB, DAE, 3DS, X3D/WRL, STL, PLY, ABC, USD, BLEND, XNALara .mesh.ascii, P3D, ZIP/7Z/RAR'
TEXTURE_EXTS = ('.png', '.jpg', '.jpeg', '.tga', '.tif', '.tiff', '.bmp', '.dds', '.exr', '.hdr', '.webp', '.paa')


def _ext(path):
    low = path.lower()
    return '.ascii' if low.endswith('.mesh.ascii') else os.path.splitext(low)[1]


def _enable(module):
    try:
        addon_utils.enable(module, default_set=False)
    except Exception:
        pass


# ---------------------------------------------------------------- archives
def _safe_extract_zip(path, dest):
    with zipfile.ZipFile(utils.long_path(path)) as z:
        for info in z.infolist():
            name = info.filename.replace('\\', '/')
            target = os.path.realpath(os.path.join(dest, name))
            if not target.startswith(os.path.realpath(dest) + os.sep) and target != os.path.realpath(dest):
                continue  # entries pointing outside the folder are skipped
            if info.is_dir():
                os.makedirs(target, exist_ok=True); continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(info) as src, utils.open_long(target, 'wb') as out:
                shutil.copyfileobj(src, out)


def _seven_zip():
    for p in (shutil.which('7z'), shutil.which('7za'), r'C:\Program Files\7-Zip\7z.exe', r'C:\Program Files (x86)\7-Zip\7z.exe'):
        if p and os.path.exists(p):
            return p
    return None


def extract_archive(path):
    """Unpacks beside the archive (<name>_extracted), or into temp when that folder is read-only."""
    base = os.path.splitext(os.path.basename(path))[0]
    dest = os.path.join(os.path.dirname(os.path.abspath(path)), base + '_extracted')
    try:
        os.makedirs(dest, exist_ok=True)
    except OSError:
        dest = tempfile.mkdtemp(prefix='dzob_' + base + '_')
    if _ext(path) == '.zip':
        _safe_extract_zip(path, dest)
    else:
        # 7-Zip when installed, else tar.exe built into Windows 10/11 or bsdtar (libarchive reads 7z and rar), else WinRAR / unrar
        exe = _seven_zip(); tar = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'tar.exe')
        if not os.path.exists(tar):
            tar = shutil.which('bsdtar') or ''  # GNU tar reads neither 7z nor rar
        rar = next((p for p in (r'C:\Program Files\WinRAR\WinRAR.exe', r'C:\Program Files (x86)\WinRAR\WinRAR.exe') if os.path.exists(p)), None)
        unrar = shutil.which('unrar') if _ext(path) == '.rar' else None
        r = None
        if exe:
            r = subprocess.run([exe, 'x', '-y', '-o' + dest, path], capture_output=True, text=True)
        if (r is None or r.returncode != 0) and tar and os.path.exists(tar):
            r = subprocess.run([tar, '-xf', path, '-C', dest], capture_output=True, text=True)
        if (r is None or r.returncode != 0) and rar:
            r = subprocess.run([rar, 'x', '-y', '-ibck', path, dest + os.sep], capture_output=True, text=True)
        if (r is None or r.returncode != 0) and unrar:
            r = subprocess.run([unrar, 'x', '-y', path, dest + os.sep], capture_output=True, text=True)
        if r is None:
            raise RuntimeError('%s archives need 7-Zip (7-zip.org, or p7zip), or unpack the archive by hand.' % _ext(path))
        if r.returncode != 0:
            raise RuntimeError('The archive cannot be unpacked: ' + (r.stderr or r.stdout)[-300:] + ' Unpack it by hand or install 7-Zip.')
    # archives inside archives (Sketchfab "source/model.rar")
    for root, _dirs, files in os.walk(dest):
        for f in files:
            if _ext(f) in ARCHIVE_EXTS and not os.path.isdir(os.path.join(root, os.path.splitext(f)[0] + '_extracted')):
                try: extract_archive(os.path.join(root, f))
                except Exception: pass
    return dest


def pick_model(folder):
    """Best model file in a folder tree: preferred format first, then the biggest file."""
    found = []
    for root, _dirs, files in os.walk(folder):
        if '__MACOSX' in root:
            continue
        for f in files:
            e = _ext(f)
            if e in MODEL_EXTS and not f.startswith(('~dmt_', '~dzob_')):
                p = os.path.join(root, f); found.append((MODEL_EXTS.index(e), -os.path.getsize(p), p))
    if not found:
        raise RuntimeError('The archive holds no model (' + FORMATS_TEXT + ').')
    return sorted(found)[0][2]


# ---------------------------------------------------------------- importers
def _import_obj(path):
    # new C++ importer (Blender 3.3+): faster, reads big and slightly broken files; legacy one as a fallback
    if hasattr(bpy.ops.wm, 'obj_import'):
        try:
            return bpy.ops.wm.obj_import(filepath=path)
        except Exception as error:
            first = error
    else:
        first = None
    _enable('io_scene_obj')
    if hasattr(bpy.ops.import_scene, 'obj'):
        return bpy.ops.import_scene.obj(filepath=path)
    raise first or RuntimeError('No OBJ importer is available')


def _import_blend(path):
    with bpy.data.libraries.load(path, link=False) as (src, dst):
        dst.objects = list(src.objects)
    for o in dst.objects:
        if o is not None and o.name not in bpy.context.scene.collection.objects:
            bpy.context.scene.collection.objects.link(o)


def _import_fbx(context, path, notes):
    from . import fbx_compat, import_xps
    try:
        fbx_compat.import_fbx(path)
    except Exception as error:
        other = import_xps.find_ascii_beside(path)  # XNALara copy beside a file nothing else opens
        if not other:
            raise
        import_xps.import_ascii(context, other); notes.append('The FBX could not be opened, the XNALara copy beside it was used.')
        return
    kind, ver = fbx_compat.file_kind(path)
    if kind == 'ascii' or ver < 7100:
        notes.append('%s FBX %d.%d converted to binary FBX 7.4.' % ('ASCII' if kind == 'ascii' else 'Binary', ver // 1000, ver % 1000 // 100))


def _run(context, path, notes):
    e = _ext(path)
    if e == '.fbx':
        _import_fbx(context, path, notes)
    elif e == '.obj':
        _import_obj(path)
    elif e in ('.gltf', '.glb'):
        _enable('io_scene_gltf2'); bpy.ops.import_scene.gltf(filepath=path)
    elif e == '.dae':
        if not hasattr(bpy.ops.wm, 'collada_import'):
            raise RuntimeError('Blender %d.%d no longer reads DAE (Collada). Convert the model to FBX or glTF, or use Blender 4.5.' % bpy.app.version[:2])
        bpy.ops.wm.collada_import(filepath=path)
    elif e == '.3ds':
        _enable('io_scene_3ds')
        if not hasattr(bpy.ops.import_scene, 'autodesk_3ds'):
            raise RuntimeError('This Blender has no 3DS import (since 4.2 it is the extension "Autodesk 3DS format" from extensions.blender.org).')
        bpy.ops.import_scene.autodesk_3ds(filepath=path)
    elif e in ('.x3d', '.wrl'):
        _enable('io_scene_x3d')
        if not hasattr(bpy.ops.import_scene, 'x3d'):
            raise RuntimeError('This Blender has no X3D/VRML import (since 4.2 it is the extension "Web3D X3D/VRML2" from extensions.blender.org).')
        bpy.ops.import_scene.x3d(filepath=path)
    elif e == '.stl':
        if hasattr(bpy.ops.wm, 'stl_import'):
            bpy.ops.wm.stl_import(filepath=path)
        else:
            _enable('io_mesh_stl'); bpy.ops.import_mesh.stl(filepath=path)
    elif e == '.ply':
        if hasattr(bpy.ops.wm, 'ply_import'):
            bpy.ops.wm.ply_import(filepath=path)
        else:
            _enable('io_mesh_ply'); bpy.ops.import_mesh.ply(filepath=path)
    elif e == '.abc':
        bpy.ops.wm.alembic_import(filepath=path, as_background_job=False)
    elif e in ('.usd', '.usda', '.usdc', '.usdz'):
        bpy.ops.wm.usd_import(filepath=path)
    elif e == '.blend':
        _import_blend(path)
    elif e == '.ascii':
        from . import import_xps
        import_xps.import_ascii(context, path)
    elif e == '.p3d':
        bpy.ops.dzob.import_p3d(filepath=path)
    else:
        raise RuntimeError('Unsupported file type %s. Supported: %s' % (e, FORMATS_TEXT))


# ---------------------------------------------------------------- repairs
def relink_textures(images, folder):
    """Images whose stored path does not exist (author's own disk) are found by file name in the model's folder tree."""
    index = {}
    for root, _dirs, files in os.walk(folder):
        for f in files:
            if os.path.splitext(f)[1].lower() in TEXTURE_EXTS:
                index.setdefault(f.lower(), os.path.join(root, f))
                index.setdefault(os.path.splitext(f)[0].lower(), os.path.join(root, f))
    fixed = 0
    for img in images:
        if img.source != 'FILE' or img.packed_file:
            continue
        fp = bpy.path.abspath(img.filepath) if img.filepath else ''
        if fp and os.path.exists(fp):
            continue
        name = os.path.basename(fp.replace('\\', '/')).lower() or img.name.lower()
        cand = index.get(name) or index.get(os.path.splitext(name)[0])
        if cand:
            img.filepath = cand; fixed += 1
            try: img.reload()
            except Exception: pass
    return fixed


def _world_size(objs):
    import mathutils
    lo = mathutils.Vector((1e18,) * 3); hi = -lo
    for o in objs:
        if o.type != 'MESH' or not o.data.vertices:
            continue
        for c in o.bound_box:
            w = o.matrix_world @ mathutils.Vector(c); lo = mathutils.Vector(map(min, lo, w)); hi = mathutils.Vector(map(max, hi, w))
    return max(hi - lo) if hi.x >= lo.x else 0.0


def fix_units(objs):
    """A whole model under 2 cm came in with a wrong unit: scale it by 100 (at most twice). Returns the factor."""
    import mathutils
    size = _world_size(objs); factor = 1.0
    while 0 < size * factor < 0.02 and factor < 1e4:
        factor *= 100.0
    if factor != 1.0:
        roots = [o for o in objs if o.parent is None or o.parent not in objs]
        S = mathutils.Matrix.Scale(factor, 4)
        for o in roots:
            o.matrix_world = S @ o.matrix_world
        bpy.context.view_layer.update()
    return factor


def center_import(context, objs, ground=True):
    """Moves the whole import so the centre of its footprint sits at the origin and (ground=True) its bottom on z=0,
    or (ground=False) the centre of its box at the origin. Downloaded models often sit metres away from the origin.
    Returns a note for the report."""
    import mathutils
    context.view_layer.update()
    lo = mathutils.Vector((1e18,) * 3); hi = -lo
    for o in objs:
        if o.type != 'MESH' or not o.data.vertices:
            continue
        for c in o.bound_box:
            w = o.matrix_world @ mathutils.Vector(c); lo = mathutils.Vector(map(min, lo, w)); hi = mathutils.Vector(map(max, hi, w))
    if hi.x < lo.x:
        return ''
    mid = (lo + hi) * 0.5
    move = mathutils.Vector((-mid.x, -mid.y, -lo.z if ground else -mid.z))
    if move.length < 1e-4:
        return 'The model was already centred.'
    roots = [o for o in objs if o.parent is None or o.parent not in objs]
    T = mathutils.Matrix.Translation(move)
    for o in roots:
        o.matrix_world = T @ o.matrix_world
    context.view_layer.update()
    return 'Centred (moved by %.2f, %.2f, %.2f m).' % tuple(move)


def import_any(context, path):
    """Imports path (model or archive). Returns (new objects, notes for the report, the model file used)."""
    notes = []; search = None
    if _ext(path) in ARCHIVE_EXTS:
        search = extract_archive(path); path = pick_model(search)
        notes.append('From the archive: %s' % os.path.relpath(path, search))
    if not os.path.exists(utils.long_path(path)):
        raise RuntimeError('The file does not exist: %s' % path)
    if bpy.ops.object.mode_set.poll():
        bpy.ops.object.mode_set(mode='OBJECT')
    before = set(bpy.data.objects); images_before = set(bpy.data.images)
    _run(context, path, notes)
    new = [o for o in bpy.data.objects if o not in before]
    folder = os.path.dirname(os.path.abspath(path))
    if os.path.basename(folder).lower() in ('source', 'sources', 'model', 'models', 'mesh', 'meshes', 'fbx', 'obj'):
        folder = os.path.dirname(folder)  # Sketchfab: source/ and textures/ side by side
    fixed = relink_textures(set(bpy.data.images) - images_before, search or folder)
    if fixed:
        notes.append('Found %d texture(s) by name.' % fixed)
    factor = fix_units(new)
    if factor != 1.0:
        notes.append('The model was tiny (wrong units), scaled up %dx.' % factor)
    return new, notes, path
