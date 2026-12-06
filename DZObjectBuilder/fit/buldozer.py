# Preview in Buldozer with one button, as from Object Builder.
#
# Buldozer (DayZ_x64.exe -buldozer) gets its model from Object Builder through Object Builder's own
# shared memory, so the model is saved as a P3D and opened in Object Builder from DayZ Tools, which
# starts Buldozer itself:
#
#   - Object Builder's "External Viewer" is set to the game's DayZ_x64.exe -buldozer when it is unset
#     or points to a missing file;
#   - "Start viewer during startup time" is switched on for this one start only, so Buldozer comes up
#     with the opened model. (DayZ Model Tools sends the menu command View > Viewers > Buldozer >
#     Start/Restart to the window instead, which only works on Windows. The startup option works the
#     same under Wine.) The option is Object Builder's own setting, kept in the registry, so left on it
#     would start Buldozer every time the user opens Object Builder: it is put back to what it was as
#     soon as Buldozer is up, again when Object Builder exits (it saves its settings then), and on the
#     next start of the add-on when Blender was closed in between (a note in the Blender user folder).
#
# What is shown: the P3D of the last Create of the current kind (exactly what goes into the game),
# else the selected LOD objects (or the LODs in the collection of the active object), else the
# selected meshes (or every visible one) joined into one LOD 1.
#
# Ported from DayZ Model Tools (MIT), see data/CREDITS.md.


import os
import shlex
import subprocess
import tempfile

import bpy

from . import host
from ..utilities import dayz_tools


OB_KEY = r"Software\Bohemia Interactive\DayZ Tools\Object Builder\CConfig"
VIEWER_VALUE = "%External Viewer"
STARTUP_VALUE = "#Start viewer during startup time"
OBJECT_BUILDER = ("Bin", "ObjectBuilder", "ObjectBuilder.exe")

_STATE = {"process": None, "generation": 0}


def object_builder_exe():
    return dayz_tools.tool_path(host.prefs(), OBJECT_BUILDER)


def viewer_command(game):
    """Command line of the external viewer, as Object Builder runs it (Windows paths)."""

    prefs = host.prefs()
    mappings = dayz_tools.drive_mappings(dayz_tools.wine_prefix(prefs)) if os.name != "nt" else None
    # Proton keeps only some of the prefix's drive letters (c:, z:, and P: when the work drive is
    # linked): a game under another Steam library letter would not be found. Z: always works.
    exe = dayz_tools.win_path(os.path.join(game, "DayZ_x64.exe"), [m for m in mappings if m[0] in ("P", "Z")] if mappings else None)
    profiles = dayz_tools.win_path(os.path.join(preview_dir(), "profile"), mappings)
    os.makedirs(os.path.join(preview_dir(), "profile"), exist_ok=True)

    command = '"%s" -buldozer -noland -window -nopause -profiles="%s"' % (exe, profiles)
    if os.name != "nt" and _proton_steam_stub():
        # DayZ needs the Steam client. Proton bridges it only into what its steam.exe starts, and
        # Object Builder starts the viewer itself, so the viewer goes through that steam.exe too.
        command = '"%s" %s' % (STEAM_STUB, command)

    return command


STEAM_STUB = r"C:\windows\system32\steam.exe"


def _proton_steam_stub():
    prefix = dayz_tools.wine_prefix(host.prefs())
    return bool(prefix) and os.path.exists(os.path.join(prefix, "drive_c", "windows", "system32", "steam.exe")) and bool(dayz_tools.find_proton(prefix))


# ---------------------------------------------------------------------------------------- registry

def _reg_windows_read(name):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, OB_KEY) as key:
            return str(winreg.QueryValueEx(key, name)[0] or "")
    except Exception:
        return ""


def _reg_windows_write(values):
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, OB_KEY) as key:
        for name, value in values.items():
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def _wine_user_reg():
    prefix = dayz_tools.wine_prefix(host.prefs())
    return os.path.join(prefix, "user.reg") if prefix else ""


def _reg_wine_read(name):
    """Value from the prefix's user.reg (reading the file needs no Wine process). While a wineserver runs
    the file can lag behind the live registry by a while; every caller only needs that much."""

    path = _wine_user_reg()
    if not path or not os.path.isfile(path):
        return ""

    section = "[" + OB_KEY.replace("\\", "\\\\") + "]"
    wanted = '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"='
    inside = False
    with open(path, encoding="utf8", errors="replace") as file:
        for line in file:
            if line.startswith("["):
                inside = line.lower().startswith(section.lower())
                continue
            if inside and line.startswith(wanted):
                value = line[len(wanted):].strip()
                if value.startswith('"') and value.endswith('"'):
                    return value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
                return ""

    return ""


def _wine_for_registry(prefs):
    """Wine launcher for `reg add`. Proton's own wine when the prefix is a Proton one: Object Builder runs
    under Proton, and a wine of another version cannot talk to its running wineserver."""

    launcher = (prefs.tools_launcher or "wine").strip()
    if launcher in ("wine", "proton"):
        proton = dayz_tools.find_proton(dayz_tools.wine_prefix(prefs))
        if proton:
            for sub in ("files", "dist"):
                wine = os.path.join(os.path.dirname(proton), sub, "bin", "wine")
                if os.path.isfile(wine):
                    return [wine]
    return shlex.split(launcher)


def _writer():
    """A function that writes Object Builder settings, made in the main thread (it reads the add-on
    preferences) so that a worker thread can call it."""

    if os.name == "nt":
        return _reg_windows_write

    prefs = host.prefs()
    env = dayz_tools.tool_environment(prefs)
    launcher = _wine_for_registry(prefs)

    def write(values):
        for name, value in values.items():
            subprocess.run(launcher + ["reg", "add", "HKCU\\" + OB_KEY, "/v", name, "/t", "REG_SZ", "/d", value, "/f"],
                           env=env, capture_output=True, timeout=60)

    return write


def _read(name):
    return _reg_windows_read(name) if os.name == "nt" else _reg_wine_read(name)


def _write(values):
    _writer()(values)


def _viewer_exists(command):
    if os.name != "nt" and command and "DZOB_Buldozer" in command and command != viewer_command(dayz_tools.game_dir(host.prefs()) or ""):
        return False  # set by an older version of this add-on: write the current form
    if command and command.lower().startswith('"' + STEAM_STUB.lower()):
        command = command[len(STEAM_STUB) + 2:].strip()
    exe = command.split(" -", 1)[0].strip().strip('"') if command else ""
    if not exe:
        return False
    if os.name == "nt":
        return os.path.isfile(exe)

    for letter, root in dayz_tools.drive_mappings(dayz_tools.wine_prefix(host.prefs())):
        if exe[:2].upper() == letter + ":":
            return os.path.isfile(os.path.join(root, *exe[3:].split("\\")))

    return False


def ensure_viewer():
    """Point Object Builder at Buldozer. Returns the viewer command. Starting it on startup is switched on
    by launch() for its own start only."""

    current = _read(VIEWER_VALUE)
    values = {}
    if not _viewer_exists(current):
        game = dayz_tools.game_dir(host.prefs())
        if not game:
            raise RuntimeError("DayZ (DayZ_x64.exe) was not found for Buldozer: set the game folder in the add-on preferences")
        current = viewer_command(game)
        values[VIEWER_VALUE] = current

    if values:
        _write(values)

    return current


# ------------------------------------------------------------------- "Start viewer during startup"

def _restore_note():
    return os.path.join(bpy.utils.user_resource('DATAFILES'), "dzob_buldozer_startup.txt")


def _viewer_pids():
    """Process ids of the running Buldozers (DayZ_x64.exe -buldozer)."""

    found = set()
    if os.name == "nt":
        try:
            out = subprocess.run(["wmic", "process", "where", "name='DayZ_x64.exe'", "get", "CommandLine,ProcessId", "/format:csv"],
                                 capture_output=True, text=True, timeout=20, creationflags=0x08000000).stdout
        except Exception:
            return found
        for line in out.splitlines():
            if "-buldozer" in line.lower():
                found.add(line.rsplit(",", 1)[-1].strip())
        return found

    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open("/proc/%s/cmdline" % pid, "rb") as file:
                line = file.read().lower()
        except OSError:
            continue
        if b"dayz_x64.exe" in line and b"-buldozer" in line:
            found.add(pid)
    return found


def _switch_startup_on():
    """Switch "Start viewer during startup time" on for one start of Object Builder. Returns the function
    that puts the old value back (safe to call more than once and from a worker thread)."""

    write = _writer()
    note = _restore_note()
    old = _read(STARTUP_VALUE)
    if old == "1":
        old = ""  # left on by an older version of this add-on: do not keep that
    else:
        try:
            os.makedirs(os.path.dirname(note), exist_ok=True)
            with open(note, "w", encoding="utf8") as file:
                file.write(old)
        except OSError:
            pass
    write({STARTUP_VALUE: "1"})

    def restore():
        try:
            write({STARTUP_VALUE: old})
        except Exception as ex:
            print("DZOB: could not switch Object Builder's \"%s\" back: %s" % (STARTUP_VALUE[1:], ex))

    return restore, note


def _watch(process, restore, note, before, generation, timeout=300):
    """Worker thread: put the option back once a new Buldozer is up (Object Builder has read the option by
    then), and again when Object Builder exits, which writes its settings back. A watcher of an earlier
    start that ends after a new start leaves the option to the new one."""

    import time

    def current():
        return _STATE["generation"] == generation

    started = time.monotonic()
    while process.poll() is None and time.monotonic() - started < timeout and not (_viewer_pids() - before):
        time.sleep(2)
    if current():
        restore()

    process.wait()
    time.sleep(3)
    if not current():
        return
    restore()
    try:
        os.remove(note)
    except OSError:
        pass


def restore_startup():
    """On add-on start: put the option back after a Blender that was closed while Object Builder ran,
    and switch it off when an older version of the add-on left it on for its own viewer."""

    note = _restore_note()
    values = {}
    if os.path.isfile(note):
        with open(note, encoding="utf8") as file:
            values[STARTUP_VALUE] = file.read().strip()
    elif _read(STARTUP_VALUE) == "1" and "DZOB_Buldozer" in _read(VIEWER_VALUE):
        values[STARTUP_VALUE] = ""

    if not values:
        return

    write = _writer()

    def work():
        write(values)
        try:
            os.remove(note)
        except OSError:
            pass

    import threading
    threading.Thread(target=work, daemon=True).start()


# ------------------------------------------------------------------------------------ what to show

def preview_dir():
    root = host.project_root()
    base = os.path.join(root, "DZOB_Buldozer") if root and os.path.isdir(root) else os.path.join(tempfile.gettempdir(), "DZOB_Buldozer")
    os.makedirs(base, exist_ok=True)
    return base


def remember(context, kind, path):
    """Called by Create: the next preview of this kind shows the built model."""

    context.scene["dzob_last_p3d_" + kind] = path


def _built_p3d(context, kind):
    if kind:
        path = context.scene.get("dzob_last_p3d_" + kind, "")
        if path and os.path.isfile(path):
            return path

    for obj in [context.active_object] + list(context.selected_objects):
        for collection in (getattr(obj, "users_collection", None) or ()):
            path = collection.get("dmt_p3d", "") or collection.get("dzob_p3d", "")
            if path and os.path.isfile(path):
                return path

    return ""


def _lod_candidates(context):
    selected = [obj for obj in context.selected_objects if obj.type == 'MESH']
    pool = []
    for obj in selected or ([context.active_object] if context.active_object else []):
        for collection in obj.users_collection:
            if collection is not context.scene.collection:
                pool.extend(item for item in collection.all_objects if item.type == 'MESH')

    pool = pool or selected
    return pool if host.lod_objects_from_candidates(pool) else []


def _visible_meshes(context):
    selected = [obj for obj in context.selected_objects if obj.type == 'MESH']
    if selected:
        return selected

    return [obj for obj in context.visible_objects if obj.type == 'MESH' and not obj.get("dmt_check_preview")]


def _export_raw(context, objects, path):
    """Plain meshes: a temporary joined copy as LOD 1 (the originals stay as they are)."""

    import bmesh

    depsgraph = context.evaluated_depsgraph_get()
    bm = bmesh.new()
    materials = []
    slot = {}
    for obj in objects:
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        try:
            remap = []
            for material in mesh.materials:
                key = material.name if material else ""
                if key not in slot:
                    slot[key] = len(materials)
                    materials.append(material)
                remap.append(slot[key])

            temp = mesh.copy()
            try:
                temp.transform(obj.matrix_world)
                for polygon in temp.polygons:
                    polygon.material_index = remap[polygon.material_index] if polygon.material_index < len(remap) else 0
                bm.from_mesh(temp)
            finally:
                bpy.data.meshes.remove(temp)
        finally:
            evaluated.to_mesh_clear()

    big = [face for face in bm.faces if len(face.verts) > 4]
    if big:
        bmesh.ops.triangulate(bm, faces=big)
    if not bm.faces:
        bm.free()
        raise RuntimeError("The selection has no faces")

    mesh = bpy.data.meshes.new("DZOB_Buldozer_LOD1")
    bm.to_mesh(mesh)
    bm.free()
    for material in materials:
        mesh.materials.append(material)

    obj = bpy.data.objects.new("DZOB_Buldozer_LOD1", mesh)
    context.scene.collection.objects.link(obj)
    try:
        host.set_lod(obj, 'RESOLUTION', 1.0)
        host.export_p3d_objects(context.scene, [obj], path)
    finally:
        bpy.data.objects.remove(obj)
        bpy.data.meshes.remove(mesh)


def prepare_p3d(context, kind=""):
    """(path of the P3D to show, what it is)."""

    path = _built_p3d(context, kind)
    if path:
        return path, "built model %s" % os.path.basename(path)

    name = host.safe_name(getattr(context.active_object, "name", "") or "model")
    out = os.path.join(preview_dir(), name + ".p3d")
    lods = _lod_candidates(context)
    if lods:
        host.export_p3d_objects(context.scene, lods, out)
        return out, "%d LOD(s)" % len(host.lod_objects_from_candidates(lods))

    meshes = _visible_meshes(context)
    if not meshes:
        raise RuntimeError("Nothing to show: select a model or import one")

    _export_raw(context, meshes, out)
    return out, "%d object(s) as LOD 1" % len(meshes)


# ---------------------------------------------------------------------------------------- process

def running():
    process = _STATE["process"]
    return process is not None and process.poll() is None


def close():
    """Close the Object Builder this add-on started (Buldozer closes with it under Wine)."""

    process = _STATE["process"]
    if process is not None and process.poll() is None:
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/F", "/T"], capture_output=True, timeout=10, creationflags=0x08000000)
            else:
                import signal
                os.killpg(process.pid, signal.SIGTERM)
        except Exception:
            pass

    _STATE["process"] = None


def launch(path):
    exe = object_builder_exe()
    if not exe:
        raise RuntimeError("Object Builder was not found in DayZ Tools (Bin\\ObjectBuilder\\ObjectBuilder.exe): set the DayZ Tools folder in the add-on preferences")

    ensure_viewer()
    close()
    before = _viewer_pids()
    _STATE["generation"] += 1
    restore, note = _switch_startup_on()

    prefs = host.prefs()
    if os.name == "nt":
        try:
            process = subprocess.Popen([exe, path], cwd=os.path.dirname(exe))
        except Exception:
            restore()
            raise
    else:
        # Through Proton when there is one: Buldozer is DayZ_x64.exe, which needs the Steam client,
        # and only Proton bridges it into the prefix. Object Builder starts Buldozer as its child,
        # so the child inherits Proton and the Steam variables.
        mappings = dayz_tools.drive_mappings(dayz_tools.wine_prefix(prefs))
        target = dayz_tools.win_path(path, mappings)
        proton = None if (prefs.tools_launcher or "wine").strip() not in ("wine", "proton") else dayz_tools.proton_command(prefs, exe, [target])
        if proton:
            command, env = proton
        else:
            command, env = dayz_tools.build_command(prefs, exe, [target]), dayz_tools.tool_environment(prefs)
        try:
            process = subprocess.Popen(command, cwd=os.path.dirname(exe), env=env,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except Exception:
            restore()
            raise

    import threading
    threading.Thread(target=_watch, args=(process, restore, note, before, _STATE["generation"]), daemon=True).start()

    _STATE["process"] = process
    return process
