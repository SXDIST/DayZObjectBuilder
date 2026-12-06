# Locating DayZ Tools and the game, and running the DayZ Tools command line programs.
#
# Windows runs the executables directly. Everywhere else they run through a launcher (Wine by
# default, in the Proton prefix Steam created for DayZ Tools when there is one), and every path
# handed to them is translated to the Z: drive Wine maps onto the Linux root.
#
# Nothing here scans whole disks or runs from a panel's draw(): detection reads the registry and
# the Steam library list, which is cheap, and the result is cached until the preferences change.
#
# No bpy import: the module is shared by the operators and the Blender-free tests.


import os
import glob
import re
import shlex
import shutil
import subprocess


STEAM_APP_GAME = "221100"
STEAM_APP_TOOLS = "830640"

GAME_MARKERS = ("DayZ_x64.exe", "DayZDiag_x64.exe")
TOOLS_MARKER = os.path.join("Bin", "Binarize", "binarize.exe")

IMAGE_TO_PAA = ("Bin", "ImageToPAA", "ImageToPAA.exe")
ADDON_BUILDER = ("Bin", "AddonBuilder", "AddonBuilder.exe")
CFG_CONVERT = ("Bin", "CfgConvert", "CfgConvert.exe")


class ToolError(RuntimeError):
    pass


# Windows MAX_PATH workaround, kept inline so the module stays free of bpy. See generic.long_path.
def _long_path(path):
    if os.name != "nt" or path.startswith("\\\\?\\"):
        return path

    normalized = os.path.abspath(path)
    if normalized.startswith("\\\\"):
        return "\\\\?\\UNC\\" + normalized[2:]

    return "\\\\?\\" + normalized


# ----------------------------------------------------------------------------
# Detection
# ----------------------------------------------------------------------------

def _registry_value(root_name, key, value, view=0):
    try:
        import winreg
    except ImportError:
        return ""

    try:
        root = getattr(winreg, root_name)
        with winreg.OpenKey(root, key, 0, winreg.KEY_READ | view) as handle:
            return str(winreg.QueryValueEx(handle, value)[0])
    except OSError:
        return ""


def steam_roots():
    """Steam install folders: the registry on Windows, the usual home folders elsewhere."""

    roots = []
    if os.name == "nt":
        roots.append(_registry_value("HKEY_CURRENT_USER", r"Software\Valve\Steam", "SteamPath"))
        roots.append(_registry_value("HKEY_LOCAL_MACHINE", r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"))
        roots.append(_registry_value("HKEY_LOCAL_MACHINE", r"SOFTWARE\Valve\Steam", "InstallPath"))
    else:
        home = os.path.expanduser("~")
        roots.append(os.path.join(home, ".local", "share", "Steam"))
        roots.append(os.path.join(home, ".steam", "steam"))
        roots.append(os.path.join(home, ".var", "app", "com.valvesoftware.Steam", ".local", "share", "Steam"))

    out = []
    for root in roots:
        if root and os.path.isdir(root):
            real = os.path.realpath(root)
            if real not in out:
                out.append(real)

    return out


def parse_library_folders(text):
    """Library paths listed in a steamapps/libraryfolders.vdf."""

    return [path.replace("\\\\", "\\") for path in re.findall(r'"path"\s+"([^"]+)"', text)]


def steam_libraries():
    libraries = []
    for root in steam_roots():
        candidates = [root]
        vdf = os.path.join(root, "steamapps", "libraryfolders.vdf")
        try:
            with open(vdf, encoding="utf-8", errors="replace") as file:
                candidates += parse_library_folders(file.read())
        except OSError:
            pass

        for path in candidates:
            path = os.path.normpath(path)
            if os.path.isdir(path):
                real = os.path.realpath(path)
                if real not in libraries:
                    libraries.append(real)

    return libraries


def normalize_install(path, markers):
    """The user may pick the install folder, Bin, a tool folder or an executable: walk up to the root."""

    if not path:
        return ""

    path = os.path.normpath(path.strip().strip('"'))
    if os.path.isfile(path):
        path = os.path.dirname(path)

    for _ in range(4):
        if any(os.path.isfile(os.path.join(path, marker)) for marker in markers):
            return path

        parent = os.path.dirname(path)
        if parent == path:
            break

        path = parent

    return ""


def _find(folder, markers, registry_candidates):
    candidates = list(registry_candidates)
    candidates += [os.path.join(library, "steamapps", "common", folder) for library in steam_libraries()]

    for candidate in candidates:
        found = normalize_install(candidate, markers)
        if found:
            return found

    return ""


def find_tools_dir():
    registry = []
    if os.name == "nt":
        registry.append(_registry_value("HKEY_CURRENT_USER", r"Software\Bohemia Interactive\Dayz Tools", "path"))
        registry.append(_registry_value("HKEY_LOCAL_MACHINE", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Steam App " + STEAM_APP_TOOLS, "InstallLocation"))

    return _find("DayZ Tools", (TOOLS_MARKER,), registry)


def find_game_dir():
    registry = []
    if os.name == "nt":
        registry.append(_registry_value("HKEY_LOCAL_MACHINE", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Steam App " + STEAM_APP_GAME, "InstallLocation"))

    return _find("DayZ", GAME_MARKERS, registry)


def find_wine_prefix():
    """The Proton prefix Steam made for DayZ Tools, when it has been started once through Steam."""

    for library in steam_libraries():
        prefix = os.path.join(library, "steamapps", "compatdata", STEAM_APP_TOOLS, "pfx")
        if os.path.isdir(prefix):
            return prefix

    return ""


_FOUND = {}


def _found(key, finder):
    """Auto-detected install, looked up once per session (an empty preference means "find it")."""

    if key not in _FOUND:
        try:
            _FOUND[key] = finder() or ""
        except Exception:
            _FOUND[key] = ""

    return _FOUND[key]


def tools_dir(prefs):
    chosen = getattr(prefs, "dayz_tools", "")
    if chosen:
        return normalize_install(chosen, (TOOLS_MARKER,))

    return _found("tools", find_tools_dir)


def game_dir(prefs):
    chosen = getattr(prefs, "game_dir", "")
    if chosen:
        return normalize_install(chosen, GAME_MARKERS)

    return _found("game", find_game_dir)


def tool_path(prefs, parts):
    root = tools_dir(prefs)
    if not root:
        return ""

    path = os.path.join(root, *parts)
    return path if os.path.isfile(path) else ""


# ----------------------------------------------------------------------------
# Running
# ----------------------------------------------------------------------------

def wine_prefix(prefs):
    return getattr(prefs, "wine_prefix", "") or find_wine_prefix()


def drive_mappings(prefix):
    """[(letter, real path)] of the Wine prefix's drives, longest path first."""

    mappings = []
    folder = os.path.join(prefix, "dosdevices") if prefix else ""
    try:
        names = os.listdir(folder)
    except OSError:
        names = []

    for name in names:
        if not re.match(r"^[a-z]:$", name):
            continue  # "d::" entries are raw devices, com/lpt are ports

        target = os.path.join(folder, name)
        if os.path.isdir(target):
            mappings.append((name[0].upper(), os.path.realpath(target)))

    if not any(letter == "Z" for letter, _path in mappings):
        mappings.append(("Z", "/"))  # Wine's default, also when there is no prefix to read

    return sorted(mappings, key=lambda item: -len(item[1]))


def win_path(path, mappings=None):
    """A path as the Windows program sees it: unchanged on Windows, on a Wine drive elsewhere.

    The most specific drive wins, so with P: mapped to the work drive /mnt/work/P/Mod becomes
    P:\\Mod and not Z:\\mnt\\work\\P\\Mod. That matters: AddonBuilder only binarizes when the
    project root is a drive root."""

    if os.name == "nt":
        return path

    real = os.path.realpath(os.path.abspath(path))
    for letter, root in mappings or [("Z", "/")]:
        if real == root or real.startswith(root.rstrip("/") + "/"):
            rest = real[len(root.rstrip("/")):].lstrip("/")
            return "%s:\\%s" % (letter, rest.replace("/", "\\"))

    return "Z:" + real.replace("/", "\\")


def is_drive_root(prefs, path):
    """Whether the program sees path as the root of a drive (P:\\), which AddonBuilder needs of the project root."""

    if not path:
        return False

    if os.name == "nt":
        drive, rest = os.path.splitdrive(os.path.abspath(path))
        return bool(drive) and rest in ("\\", "/", "")

    return re.match(r"^[A-Z]:\\$", win_path(path, drive_mappings(wine_prefix(prefs)))) is not None


def build_command(prefs, exe, args):
    """Full argv for one DayZ Tools program. args are already in the form the program expects."""

    if os.name == "nt":
        return [exe] + list(args)

    launcher = shlex.split(getattr(prefs, "tools_launcher", "") or "wine")
    if launcher == ["wine"]:
        # The Wine of the Proton that made the prefix: a different system Wine cannot share the
        # prefix with a running Proton program (Buldozer, Object Builder): "version mismatch"
        proton = find_proton(wine_prefix(prefs))
        bundled = os.path.join(os.path.dirname(proton), "files", "bin", "wine") if proton else ""
        if bundled and os.path.isfile(bundled):
            launcher = [bundled]

    if not launcher or not shutil.which(launcher[0]):
        raise ToolError("The launcher \"%s\" for the DayZ Tools programs was not found (Preferences > Paths)" % " ".join(launcher))

    return launcher + [exe] + list(args)


def find_proton(prefix=None):
    """The Proton the Wine prefix was made with (compatdata/<app>/config_info), else the newest one."""

    if os.name == "nt":
        return ""

    prefix = prefix or find_wine_prefix()
    compat = os.path.dirname(prefix) if prefix else ""
    try:
        with open(os.path.join(compat, "config_info"), encoding="utf8", errors="replace") as file:
            lines = file.read().splitlines()
    except OSError:
        lines = []

    for line in lines[1:]:
        if "/files/" in line:
            candidate = os.path.join(line.split("/files/")[0], "proton")
            if os.path.isfile(candidate):
                return candidate

    found = []
    for root in steam_roots():
        for path in glob.glob(os.path.join(root, "steamapps", "common", "Proton*", "proton")):
            found.append(path)

    return max(found, key=os.path.getmtime) if found else ""


def proton_command(prefs, exe, args, app_id="221100"):
    """(command, environment) to run a Windows program through Proton in the DayZ Tools prefix, with
    the Steam client bridged: what DayZ_x64.exe (Buldozer) needs to start. None without Proton."""

    prefix = getattr(prefs, "wine_prefix", "") or find_wine_prefix()
    proton = find_proton(prefix)
    if not proton or not prefix:
        return None

    compat = os.path.dirname(prefix)
    steam = next((root for root in steam_roots() if os.path.isdir(os.path.join(root, "steamapps"))), "")
    env = dict(os.environ)
    env.pop("STEAM_COMPAT_APP_ID", None)  # Proton would hand DayZ the DayZ Tools app id
    env.update({
        "STEAM_COMPAT_DATA_PATH": compat,
        "STEAM_COMPAT_CLIENT_INSTALL_PATH": steam,
        "SteamAppId": app_id,
        "SteamGameId": app_id,
        "WINEDEBUG": "-all",
    })
    return [proton, "run", exe] + list(args), env


def tool_environment(prefs):
    env = dict(os.environ)
    if os.name != "nt":
        prefix = wine_prefix(prefs)
        if prefix:
            env["WINEPREFIX"] = prefix
        env.setdefault("WINEDEBUG", "-all")

    return env


def run_tool(prefs, parts, args, timeout=600, cwd=None):
    """Run one DayZ Tools program. Returns (exit code, combined output). Raises ToolError if it is missing."""

    exe = tool_path(prefs, parts)
    if not exe:
        raise ToolError("%s was not found, set the DayZ Tools folder in the add-on preferences" % parts[-1])

    command = build_command(prefs, exe, args)
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=tool_environment(prefs),
            cwd=cwd or os.path.dirname(exe)
        )
    except subprocess.TimeoutExpired:
        raise ToolError("%s did not finish within %d seconds" % (parts[-1], timeout))
    except OSError as ex:
        raise ToolError("%s could not be started: %s" % (parts[-1], ex))

    return result.returncode, (result.stdout or "") + (result.stderr or "")


def image_to_paa(prefs, source, target):
    """Convert one image. A stale target is removed first, so an old file never passes as the result."""

    if os.path.isfile(_long_path(target)):
        os.remove(_long_path(target))

    mappings = drive_mappings(wine_prefix(prefs))
    code, output = run_tool(prefs, IMAGE_TO_PAA, [win_path(source, mappings), win_path(target, mappings)], timeout=300)
    if code != 0 or not os.path.isfile(_long_path(target)):
        last = [line for line in output.strip().splitlines() if not WINE_NOISE.search(line.strip())][-3:]
        raise ToolError("ImageToPAA could not convert %s (exit code %d): %s" % (os.path.basename(source), code, " | ".join(last)))

    return target


def addon_builder_args(source, destination, prefix, project, tools="", temp=None, sign_key="", binarize=True, clear=True, include=""):
    """AddonBuilder command line. All paths are already converted for the program (see win_path).

    tools is passed as -toolsDirectory: without it AddonBuilder asks a running Steam where DayZ
    Tools is, and fails when Steam is not running (always the case under Wine)."""

    args = [source, destination]
    if tools:
        args.append("-toolsDirectory=" + tools)
    if clear:
        args.append("-clear")
    if not binarize:
        args.append("-packonly")
    if prefix:
        args.append("-prefix=" + prefix)
    if project:
        args.append("-project=" + project)
    if temp:
        args.append("-temp=" + temp)
    if sign_key:
        args.append("-sign=" + sign_key)
    if include:
        args.append("-include=" + include)

    return args


# Files AddonBuilder copies into the PBO. Without -include it uses whatever list its GUI last saved,
# which on a fresh install leaves out the textures and materials.
INCLUDE_PATTERNS = ("*.p3d", "*.paa", "*.rvmat", "*.emat", "*.edds", "*.ptc", "*.c", "*.imageset", "*.layout",
                    "*.ogg", "*.wav", "*.xob", "*.anm", "*.asi", "*.ast", "*.aw", "*.txt", "*.json", "*.xml",
                    "*.csv", "*.html", "*.bisurf", "*.hpp", "*.h", "*.inc", "*.wrp", "*.lip", "*.bikb", "*.fsm")


def pbo_entries(path):
    """[(name, stored size, first 4 bytes)] of an uncompressed PBO."""

    import struct

    with open(_long_path(path), "rb") as file:
        blob = file.read()

    offset = 0
    entries = []
    while True:
        end = blob.index(b"\0", offset)
        name = blob[offset:end].decode("latin-1")
        offset = end + 1
        mime, _original, _reserved, _time, size = struct.unpack_from("<5I", blob, offset)
        offset += 20

        if not name and mime == 0x56657273:  # "Vers": header extension, key/value strings
            while True:
                end = blob.index(b"\0", offset)
                key = blob[offset:end]
                offset = end + 1
                if not key:
                    break
            continue

        if not name:
            break

        entries.append([name, size, b""])

    for entry in entries:
        entry[2] = blob[offset:offset + 4]
        offset += entry[1]

    return [tuple(entry) for entry in entries]


BUILD_ERROR = re.compile(r"\b(error|failed|cannot|can't|unable)\b", re.IGNORECASE)
# Wine and Mesa talk on stderr too; none of it is about the build.
WINE_NOISE = re.compile(r"^(MESA|pci id|libEGL|fixme:|err:|wine:|\d+:fixme)", re.IGNORECASE)


def build_errors(output):
    """Lines of AddonBuilder/binarize output that report a problem."""

    lines = []
    for line in output.splitlines():
        line = line.strip()
        if line and BUILD_ERROR.search(line) and not WINE_NOISE.search(line) and "0 error" not in line.lower():
            lines.append(line)

    return lines


def build_pbo(prefs, source, destination, prefix, project, temp=None, sign_key="", binarize=True):
    """Pack one addon folder. Returns (path of the .pbo, interesting output lines).

    With binarize the packed models are checked: AddonBuilder reports success even when binarize
    skipped them, and an MLOD model in a PBO is not what anyone wanted."""

    os.makedirs(_long_path(destination), exist_ok=True)
    pbo = os.path.join(destination, os.path.basename(os.path.normpath(source)) + ".pbo")
    if os.path.isfile(_long_path(pbo)):
        os.remove(_long_path(pbo))

    import tempfile
    work = tempfile.mkdtemp(prefix="dzob_include_")
    include = os.path.join(work, "include.lst")
    with open(include, "w") as file:
        file.write(";".join(INCLUDE_PATTERNS))

    mappings = drive_mappings(wine_prefix(prefs))
    convert = lambda path: win_path(path, mappings) if path else ""

    try:
        args = addon_builder_args(
            convert(source),
            convert(destination),
            prefix,
            convert(project),
            convert(tools_dir(prefs)),
            convert(temp) or None,
            convert(sign_key),
            binarize,
            include=convert(include)
        )
        code, output = run_tool(prefs, ADDON_BUILDER, args, timeout=1800)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    errors = build_errors(output)

    if not os.path.isfile(_long_path(pbo)):
        detail = " | ".join(errors[:5]) or " | ".join(output.strip().splitlines()[-5:])
        raise ToolError("AddonBuilder did not produce %s (exit code %d): %s" % (os.path.basename(pbo), code, detail))

    if binarize:
        raw = [name for name, _size, magic in pbo_entries(pbo) if name.lower().endswith(".p3d") and magic == b"MLOD"]
        if raw:
            errors.insert(0, "binarize skipped %d model(s), they were packed as MLOD (%s). The project root must be "
                             "a drive root such as P:\\" % (len(raw), ", ".join(raw[:3])))

    return pbo, errors
