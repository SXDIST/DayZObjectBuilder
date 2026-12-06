# Utility functions not exclusively related to a specific tool.


import os
import json
from contextlib import contextmanager
from datetime import datetime

import bpy
import bpy_extras.mesh_utils as meshutils
import bmesh

from .. import get_prefs
from . import data


# For some reason, not all operator reports are printed to the console. The behavior seems to be context dependent,
# but not certain.
def op_report(operator, mode, message):
    operator.report(mode, message)
    print("%s: %s\n" % (tuple(mode)[0].title(), message))


def abspath(path):
    if not path.startswith("//"):
        return path

    return os.path.abspath(bpy.path.abspath(path))


# On Windows, paths longer than MAX_PATH (260 characters) cannot be opened with the regular API.
# Deeply nested targets (eg. unpacked game asset trees) easily exceed this, especially once a
# temporary ".<timestamp>.temp" suffix is appended during export. Prefixing an absolute path with
# "\\?\" opts into the extended-length path syntax and lifts the limit. The prefix requires a
# normalized absolute path with backslash separators and no "."/".." components. On non-Windows
# platforms (and for paths that are already prefixed) the input is returned unchanged.
def long_path(path):
    if os.name != "nt":
        return path

    if path.startswith("\\\\?\\"):
        return path

    normalized = os.path.abspath(path)
    if normalized.startswith("\\\\"):  # UNC path (\\server\share\...)
        return "\\\\?\\UNC\\" + normalized[2:]

    return "\\\\?\\" + normalized


# Wrapper around the builtin open() that transparently handles Windows long paths. Use this instead
# of open() for any file whose path is user-supplied or otherwise unbounded in length (import/export
# targets, texture and material files, etc.).
def open_long(path, mode="r", **kwargs):
    return open(long_path(path), mode, **kwargs)


def is_valid_idx(index, subscriptable):
    return len(subscriptable) > 0 and 0 <= index < len(subscriptable)


def draw_panel_header(panel):
    """Panels used to show a link to the upstream Arma 3 Object Builder manual here. The links pointed
    at another game's documentation and cluttered every header, so headers stay plain; the manual is
    still in the Help menu."""

    return


@contextmanager
def edit_bmesh(obj, loop_triangles = False, destructive = False):
    mesh = obj.data
    if obj.mode == 'EDIT':
        try:
            yield bmesh.from_edit_mesh(mesh)
        finally:
            bmesh.update_edit_mesh(mesh, loop_triangles=loop_triangles, destructive=destructive)
    else:
        try:
            bm = bmesh.new()
            bm.from_mesh(mesh)
            yield bm
        finally:
            bm.to_mesh(mesh)
            bm.free()


@contextmanager
def query_bmesh(obj):
    mesh = obj.data
    if obj.mode == 'EDIT':
        try:
            bm = bmesh.from_edit_mesh(mesh)
            yield bm
        finally:
            bm.free()
    else:
        try:
            bm = bmesh.new()
            bm.from_mesh(mesh)
            yield bm
        finally:
            bm.free()


def get_loose_components(obj):
    mesh = obj.data
    mesh.calc_loop_triangles()
    chunks = meshutils.mesh_linked_triangles(mesh)

    component_verts = []
    component_tris = []

    for chunk in chunks:
        component_tris.append(chunk)
        component_verts.append(list({vert for tri in chunk for vert in tri.vertices}))
    
    return component_verts, component_tris


def get_closed_components(obj, selected_only = False):
    def is_contiguous_chunk(bm, chunk):
        if len(chunk) < 4:
            return False
        
        face_indices = set([tri.polygon_index for tri in chunk])
        for idx in face_indices:
            for edge in bm.faces[idx].edges:
                if not edge.is_contiguous:
                    return False

        return True
    
    def is_selected(bm: bmesh.types.BMesh, chunk):
        vert_indices = list({vidx for tri in chunk for vidx in tri.vertices})
        for idx in vert_indices:
            if not bm.verts[idx].select:
                return False
        
        return True
    
    mesh = obj.data
    mesh.calc_loop_triangles()
    chunks = meshutils.mesh_linked_triangles(mesh)

    component_verts = []
    component_tris = []
    no_ignored = True

    with query_bmesh(obj) as bm:
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()

        for chunk in chunks:
            if not is_contiguous_chunk(bm, chunk):
                no_ignored = False
                continue

            if selected_only and obj.mode == 'EDIT' and not is_selected(bm, chunk):
                no_ignored = False
                continue

            component_tris.append(chunk)
            component_verts.append(list({vert_id for tri in chunk for vert_id in tri.vertices}))

    return component_verts, component_tris, no_ignored


def force_mode_object():
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.reveal()
    bpy.ops.mesh.select_all(action='DESELECT')
    bpy.ops.object.mode_set(mode='OBJECT')


def force_mode_edit():
    force_mode_object()
    bpy.ops.object.mode_set(mode='EDIT')


def create_selection(obj, selection):
    group = obj.vertex_groups.get(selection, None)
    if not group:
        group = obj.vertex_groups.new(name=selection.strip())

    group.add([vert.index for vert in obj.data.vertices], 1, 'REPLACE')


def clear_uvs(obj):
    uvs = [uv for uv in obj.data.uv_layers]

    while uvs:
        obj.data.uv_layers.remove(uvs.pop())


def replace_slashes(path):
    return path.replace("/", "\\")


# Attempt to restore absolute paths to the set project root (P drive by default).
def restore_absolute(path, extension = ""):
    path = replace_slashes(path.strip().lower())
    
    if path == "":
        return ""
    
    if os.path.splitext(path)[1].lower() != extension:
        path += extension
    
    root = abspath(get_prefs().project_root).lower()
    if not path.startswith(root):
        abs_path = os.path.join(root, path)
        if os.path.exists(abs_path):
            return abs_path
    
    return path


def make_relative(path, root):
    path = path.lower()
    root = root.lower()
    
    if root != "" and path.startswith(root):
        return os.path.relpath(path, root)
    
    drive = os.path.splitdrive(path)[0]
    if drive:
       path = os.path.relpath(path, drive)
    
    return path


def format_path(path, root = "", to_relative = True, extension = True):
    path = replace_slashes(path.strip())
    
    if to_relative:
        root = replace_slashes(root.strip())
        path = make_relative(path, root)
        
    if not extension:
        path = os.path.splitext(path)[0]
        
    return path


def load_common_data(scene):
    custom_path = abspath(get_prefs().custom_data)
    builtin = data.common_data
    json_data = {}
    try:
        with open_long(custom_path, encoding="utf-8") as file:
            json_data = json.load(file)
    except (OSError, ValueError):
        pass

    common = {key: {**builtin[key], **json_data.get(key, {})} for key in builtin}

    scene_props = scene.a3ob_commons
    scene_props.items.clear()
    for category, items in common.items():
        for name, value in items.items():
            item = scene_props.items.add()
            item.name = name
            item.value = value
            item.type = category.upper()
    
    scene_props.items_index = 0


class ExportFileHandler():
    def __init__(self, filepath, mode):
        timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
        self.filepath = filepath
        self.temppath = "%s.%s.temp" % (filepath, timestamp)
        self.mode = mode
        self.file = None
        addon_pref = get_prefs()
        self.backup_old = addon_pref.create_backups
        self.preserve_faulty = addon_pref.preserve_faulty_output

    def __enter__(self):
        file = open(long_path(self.temppath), self.mode)
        self.file = file

        return file

    def __exit__(self, exc_type, exc_value, traceback):
        self.file.close()

        if exc_type is None:
            if os.path.isfile(long_path(self.filepath)) and self.backup_old:
                self.force_rename(self.filepath, self.filepath + ".bak")

            self.force_rename(self.temppath, self.filepath)

        elif not self.preserve_faulty:
            os.remove(long_path(self.temppath))

    @staticmethod
    def force_rename(old, new):
        old = long_path(old)
        new = long_path(new)
        if os.path.isfile(new):
            os.remove(new)

        os.rename(old, new)
