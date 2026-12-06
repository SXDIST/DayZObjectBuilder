# Asset fitting: turns a downloaded model into a complete DayZ asset of a given kind (item, weapon,
# vehicle, building, creature, clothing) by matching it to a vanilla template. Ported from DayZ
# Model Tools (MIT, see data/CREDITS.md) and adapted to DZOB.
#
#   host       the bridge to the rest of the add-on (LOD markers, P3D export, textures, packing)
#   library    the vanilla library, built on the user's machine from P:\DZ (never shipped)
#   buldozer   preview in Buldozer through Object Builder
#   p3d        DMT's small MLOD reader / writer, used by the fit modules
#   *_fit, *_templates, ...   the ported algorithms, one area each
#
# Submodules are imported where they are used (from ..fit import weapon_fit), so a broken area
# never stops the add-on from registering.


import sys
from importlib import reload


def reload_loaded():
    """Reload the fit submodules that are loaded (editing the add-on live in Blender)."""

    prefix = __name__ + "."
    for name, module in list(sys.modules.items()):
        if name.startswith(prefix) and module is not None:
            try:
                reload(module)
            except Exception as ex:
                print("DZOB: could not reload %s: %s" % (name, ex))
