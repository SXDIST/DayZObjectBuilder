# The vanilla library: what the fit modules know about vanilla DayZ (weapon, vehicle and creature
# templates, item grips, optics, special LODs, the reference body), built on the user's machine
# from their own unpacked game data under the project root (P:\DZ).
#
# DayZ Model Tools shipped these as files derived from Bohemia's models. They are game data, so
# this GPL-3 repository must not carry them. Instead every part of the library has a builder that
# reads P:\DZ and writes its output into the user's Blender data folder (dzob_vanilla/), once.
#
# A builder is a plain function registered with @builder. It gets a Context and must not touch
# bpy: builds run in a background thread. Binarized vanilla models are read through
# ctx.mlod(path), which converts ODOL to an MLOD file in the cache the first time, readable with
# fit.p3d.read_p3d.


import os
import json
import time
import traceback


VERSION = 1  # bump to make every builder run again after a format change


class LibraryMissing(RuntimeError):
    pass


class Builder():
    def __init__(self, key, label, description, outputs, function, order):
        self.key = key
        self.label = label
        self.description = description
        self.outputs = tuple(outputs)
        self.function = function
        self.order = order


BUILDERS = {}

# Modules that register builders, one per area. A missing or broken one only leaves its part out.
BUILDER_MODULES = ("vanilla_items", "vanilla_weapons", "vanilla_vehicles", "vanilla_buildings", "vanilla_creatures", "vanilla_clothing")


def load_builders():
    import importlib
    errors = {}
    for name in BUILDER_MODULES:
        try:
            importlib.import_module(__package__ + "." + name)
        except ModuleNotFoundError as ex:
            if ex.name != __package__ + "." + name:
                errors[name] = str(ex)
        except Exception as ex:
            errors[name] = str(ex)
    for name, error in errors.items():
        print("DZOB: vanilla library builders of %s not loaded: %s" % (name, error))
    return errors


def builder(key, label, description, outputs, order=50):
    """Register a library part. outputs: file names (relative to the cache folder) it writes."""

    def wrap(function):
        BUILDERS[key] = Builder(key, label, description, outputs, function, order)
        return function

    return wrap


# ------------------------------------------------------------------------------------- locations

_OVERRIDE = {}


def cache_dir():
    """<Blender user data>/dzob_vanilla (DZOB_VANILLA_LIBRARY overrides, for tests)."""

    folder = _OVERRIDE.get("cache") or os.environ.get("DZOB_VANILLA_LIBRARY", "")
    if not folder:
        import bpy
        folder = bpy.utils.user_resource('DATAFILES', path="dzob_vanilla", create=True)
        _OVERRIDE["cache"] = folder

    os.makedirs(folder, exist_ok=True)
    return folder


def project_root():
    root = _OVERRIDE.get("root")
    if root is None:
        from . import host
        root = host.project_root()

    return root


def set_paths(cache=None, root=None):
    """Fix the folders for a background build or a test (bpy is not safe to read from a thread)."""

    if cache is not None:
        _OVERRIDE["cache"] = cache
    if root is not None:
        _OVERRIDE["root"] = root


def path(name):
    return os.path.join(cache_dir(), *name.replace("\\", "/").split("/"))


_LISTINGS = {}


def resolve(game_path, root=None):
    """Real path of a game path (DZ\\weapons\\...\\akm.p3d) under the project root, matching names
    without case as the game does. Returns "" when it does not exist."""

    root = root or project_root()
    if not root:
        return ""

    current = root
    for part in [item for item in game_path.replace("\\", "/").split("/") if item]:
        candidate = os.path.join(current, part)
        if os.path.exists(candidate):
            current = candidate
            continue

        listing = _LISTINGS.get(current)
        if listing is None:
            try:
                listing = {name.lower(): name for name in os.listdir(current)}
            except OSError:
                listing = {}
            _LISTINGS[current] = listing

        name = listing.get(part.lower())
        if name is None:
            return ""
        current = os.path.join(current, name)

    return current


def dz_root():
    return resolve("DZ")


# ------------------------------------------------------------------------------------------ status

def _stamp_path():
    return path("library.json")


def _stamps():
    try:
        with open(_stamp_path(), encoding="utf8") as file:
            return json.load(file)
    except Exception:
        return {}


def _known(key):
    """The builders register when their modules are imported: import them on first use, so a kind can
    ask for its part before anything else (the Paths panel, a build) has loaded them."""

    if key not in BUILDERS:
        load_builders()
    return key in BUILDERS


def is_built(key):
    if not _known(key):
        return False
    entry = _stamps().get(key)
    if not entry or entry.get("version") != VERSION:
        return False

    return all(os.path.exists(path(name)) for name in BUILDERS[key].outputs)


def status():
    """[(Builder, built, error)] in build order."""

    stamps = _stamps()
    rows = []
    for item in sorted(BUILDERS.values(), key=lambda b: (b.order, b.key)):
        entry = stamps.get(item.key, {})
        rows.append((item, is_built(item.key), entry.get("error", "")))

    return rows


def require(key):
    """Raise a readable error when a part of the library has not been built."""

    if not _known(key):
        raise LibraryMissing("Unknown vanilla library part: %s" % key)

    if not is_built(key):
        raise LibraryMissing("The vanilla library is missing \"%s\". Build it in the DayZ tab > Paths & Vanilla Library "
                             "(it is read from your unpacked game data under P:\\DZ)" % BUILDERS[key].label)


_JSON = {}


def load_json(name, key=None):
    """Parsed JSON output of the library (cached). With key, require() that part first."""

    if key:
        require(key)

    file = path(name)
    stamp = os.path.getmtime(file) if os.path.exists(file) else None
    cached = _JSON.get(file)
    if cached and cached[0] == stamp:
        return cached[1]

    if stamp is None:
        raise LibraryMissing("Vanilla library file not found: %s" % name)

    with open(file, encoding="utf8") as handle:
        value = json.load(handle)

    _JSON[file] = (stamp, value)
    return value


def save_json(name, value):
    file = path(name)
    os.makedirs(os.path.dirname(file), exist_ok=True)
    with open(file, "w", encoding="utf8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=1)

    _JSON.pop(file, None)
    return file


# ------------------------------------------------------------------------------------------ build

class Context():
    """What a builder gets: logging, paths and the ODOL -> MLOD conversion."""

    def __init__(self, root, log=print):
        self.root = root
        self.log = log

    def resolve(self, game_path):
        return resolve(game_path, self.root)

    def path(self, name):
        return path(name)

    def mlod(self, source):
        """MLOD copy of a vanilla model (game path or real path), converted once into ref/."""

        real = source if os.path.isabs(source) and os.path.exists(source) else self.resolve(source)
        if not real:
            raise FileNotFoundError("Vanilla model not found under the project root: %s" % source)

        relative = os.path.relpath(real, self.root) if self.root else os.path.basename(real)
        target = path(os.path.join("ref", relative))
        if os.path.exists(target) and os.path.getmtime(target) >= os.path.getmtime(real):
            return target

        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(real, "rb") as file:
            signature = file.read(4)

        if signature == b"MLOD":
            import shutil
            shutil.copyfile(real, target)
            return target

        from ..io import data_p3d_odol as odol
        from ..io import odol_to_mlod
        with open(real, "rb") as file:
            model = odol_to_mlod.convert(odol.ODOL_File.read(file))

        temp = target + ".part"
        model.write_file(temp)
        os.replace(temp, target)
        return target

    def read_p3d(self, source):
        """fit.p3d model of a vanilla P3D (binarized or not)."""

        from . import p3d
        return p3d.read_p3d(self.mlod(source))

    def config_text(self, game_path):
        """Text of a config.cpp (or a rapified config.bin, derapified)."""

        real = self.resolve(game_path)
        if not real:
            raise FileNotFoundError("Config not found under the project root: %s" % game_path)

        with open(real, "rb") as file:
            blob = file.read()

        if blob[:4] == b"\0raP":
            raise RuntimeError("%s is rapified (config.bin): unpack the game data with config.cpp files" % game_path)

        return blob.decode("utf8", errors="replace")


def build(keys=None, log=print, force=False):
    """Run builders (all by default, only the stale ones unless force). Returns {key: error or ""}.

    Safe to call from a thread once set_paths() fixed the folders."""

    root = project_root()
    if not root or not os.path.isdir(root):
        raise LibraryMissing("Set the project root (P:\\) in the add-on preferences: the vanilla library is read from P:\\DZ")
    if not resolve("DZ", root):
        raise LibraryMissing("%s has no DZ folder. Unpack the game data to the project root first (DayZ Tools > Extract Game Data)" % root)

    stamps = _stamps()
    ctx = Context(root, log)
    results = {}
    wanted = [BUILDERS[key] for key in keys] if keys else sorted(BUILDERS.values(), key=lambda b: (b.order, b.key))
    for item in wanted:
        if not force and is_built(item.key):
            results[item.key] = ""
            continue

        log("Building %s..." % item.label)
        started = time.time()
        try:
            item.function(ctx)
            missing = [name for name in item.outputs if not os.path.exists(path(name))]
            if missing:
                raise RuntimeError("did not write " + ", ".join(missing))
            stamps[item.key] = {"version": VERSION, "time": time.time(), "seconds": round(time.time() - started, 1)}
            results[item.key] = ""
        except Exception as error:
            traceback.print_exc()
            stamps[item.key] = {"version": -1, "error": str(error)}
            results[item.key] = str(error) or type(error).__name__
            log("%s failed: %s" % (item.label, results[item.key]))

        save_json("library.json", stamps)

    return results

