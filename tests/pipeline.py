"""
Blender-free tests of the asset pipeline: config.cpp / model.cfg generation, the PBR to DayZ texture
set decisions, the rvmat layout, and the DayZ Tools command lines.

    python tests/pipeline.py

The generated configs are parsed back with the add-on's own config parser, so a syntax slip in a
template fails here and not in AddonBuilder.
"""


import importlib.util
import os
import sys
import tempfile
import unittest


_ADDON_DIR = os.path.join(os.getcwd(), "DZObjectBuilder")


def _load(name, path, package_path=None):
    spec = importlib.util.spec_from_file_location(name, path, submodule_search_locations=package_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


configgen = _load("dzob_pipeline_configgen", os.path.join(_ADDON_DIR, "utilities", "configgen.py"))
texset = _load("dzob_pipeline_texset", os.path.join(_ADDON_DIR, "utilities", "texset.py"))
dayz_tools = _load("dzob_pipeline_dayz_tools", os.path.join(_ADDON_DIR, "utilities", "dayz_tools.py"))

# io/config imports binary_handler from its parent package, so give it one
_io = _load("dzob_pipeline_io", os.path.join(_ADDON_DIR, "io", "binary_handler.py"))
sys.modules["dzob_pipeline_cfgroot"] = type(sys)("dzob_pipeline_cfgroot")
sys.modules["dzob_pipeline_cfgroot"].__path__ = [os.path.join(_ADDON_DIR, "io")]
sys.modules["dzob_pipeline_cfgroot.binary_handler"] = _io
config = _load("dzob_pipeline_cfgroot.config", os.path.join(_ADDON_DIR, "io", "config", "__init__.py"), [os.path.join(_ADDON_DIR, "io", "config")])


def parse(text, wrapped=False):
    """Parse a config; wrapped for files with top level properties (rvmat), which the parser
    only reads inside a class."""

    with tempfile.NamedTemporaryFile("w", suffix=".cpp", delete=False, encoding="utf8") as file:
        file.write(text)
        path = file.name
    try:
        tokens = config.tokenize_file(path)
        if wrapped:
            tokens = config.wrap(tokens, "rvmat")
        return config.parse(tokens)
    finally:
        os.remove(path)


class ConfigTest(unittest.TestCase):
    def spec(self, **kwargs):
        values = dict(mod_name="TestMod", model_name="tin_can", display_name="Tin Can", weight=300)
        values.update(kwargs)
        return configgen.AssetSpec(**values)

    def test_every_type_parses(self):
        for typ in ('ITEM', 'CONTAINER', 'CLOTHING', 'BUILDING', 'PROP', 'CUSTOM'):
            spec = self.spec(asset_type=typ, hidden_selections="camo", hidden_textures=["a_co.paa"],
                             health_levels=texset.health_levels(["TestMod\\tin_can\\data\\tin_can.rvmat"]),
                             sections=["camo", "zbytek"])
            name = configgen.class_name(spec)
            try:
                cfg = parse(configgen.config_cpp(spec), True)
                mcfg = parse(configgen.model_cfg(spec, [("Pelvis", ""), ("Spine", "Pelvis")]), True)
            except Exception as ex:
                self.fail("%s config does not parse: %s" % (typ, ex))

            # The whole file was read, not only its first class
            self.assertIsNotNone(cfg.get_class("rvmat/CfgPatches/TestMod_tin_can"), typ)
            self.assertIsNotNone(cfg.get_class("rvmat/CfgVehicles/" + name), typ)
            self.assertIsNotNone(mcfg.get_class("rvmat/CfgModels/tin_can"), typ)
            if typ in ('ITEM', 'CONTAINER', 'CLOTHING', 'CUSTOM'):
                self.assertIsNotNone(cfg.get_class("rvmat/CfgVehicles/%s/DamageSystem/GlobalHealth/Health" % name), typ)

    def test_names(self):
        spec = self.spec(asset_type='BUILDING', model_name="barn")
        self.assertEqual(configgen.class_name(spec), "Land_barn")
        self.assertEqual(configgen.parent_class(spec), "HouseNoDestruct")
        self.assertEqual(configgen.addon_path(spec), "TestMod\\barn")
        self.assertEqual(configgen.model_path(spec), "TestMod\\barn\\barn.p3d")

        spec = self.spec(asset_type='PROP', class_name="StaticObj_Crate")
        self.assertEqual(configgen.class_name(spec), "StaticObj_Crate")

        spec = self.spec(addon_path="/TestMod/items/can/")
        self.assertEqual(configgen.addon_path(spec), "TestMod\\items\\can")
        self.assertEqual(configgen.patch_name(spec), "TestMod_items_can")

    def test_clothing(self):
        spec = self.spec(asset_type='CLOTHING', clothing_slot="Legs")
        text = configgen.config_cpp(spec)
        self.assertIn('model = "TestMod\\tin_can\\tin_can_g.p3d";', text)
        self.assertIn('male = "TestMod\\tin_can\\tin_can.p3d";', text)
        self.assertIn('inventorySlot[] = {"Legs"};', text)

        cfg = configgen.model_cfg(spec, [("Pelvis", ""), ("Spine", "Pelvis")])
        self.assertIn('skeletonName = "DayzTemporarySkeleton";', cfg)
        self.assertIn('"spine","pelvis"', cfg)
        self.assertIn("class tin_can_g: Default", cfg)

    def test_required_addons_merge(self):
        spec = self.spec(asset_type='CLOTHING', required_addons="DZ_Data, MyBase")
        self.assertEqual(configgen.required_addons(spec), ["DZ_Data", "MyBase", "DZ_Characters"])

    def test_validate(self):
        self.assertEqual(configgen.validate(self.spec()), [])
        self.assertTrue(configgen.validate(self.spec(class_name="2bad name")))
        self.assertTrue(configgen.validate(self.spec(addon_path="Mod\\предмет")))

    def test_quotes_do_not_break_strings(self):
        text = configgen.config_cpp(self.spec(display_name='The "best" can', description="line\nbreak"))
        parse(text, True)
        self.assertIn("The 'best' can", text)


class TexsetTest(unittest.TestCase):
    def test_surface_from_name(self):
        self.assertEqual(texset.classify_surface("Gun_Barrel_Steel"), 'METAL')
        self.assertEqual(texset.classify_surface("windshield"), 'GLASS')
        self.assertEqual(texset.classify_surface("window_frame"), 'PLASTIC')  # frame is not glass
        self.assertEqual(texset.classify_surface("Stock_Walnut"), 'WOOD')
        self.assertEqual(texset.classify_surface("anything", chosen='RUBBER'), 'RUBBER')

    def test_surface_from_maps_and_type(self):
        self.assertEqual(texset.classify_surface("mat_01", transmission=1.0), 'GLASS')
        self.assertEqual(texset.classify_surface("mat_01", metal_hint=0.9), 'METAL')
        self.assertEqual(texset.classify_surface("mat_01", asset_type='CLOTHING'), 'CLOTH')
        self.assertEqual(texset.classify_surface("mat_01", asset_type='BUILDING'), 'STONE')

    def test_power_of_two(self):
        self.assertEqual(texset.power_of_two(1000), 1024)
        self.assertEqual(texset.power_of_two(3000, 2048), 2048)
        self.assertEqual(texset.power_of_two(1), 4)

    def test_specular(self):
        metal = texset.specular_strength(1.0, 1.0, 'METAL')
        plastic = texset.specular_strength(0.0, 1.0, 'PLASTIC')
        self.assertAlmostEqual(float(metal), texset.METAL_PEAK)
        self.assertLess(float(plastic), float(metal))

    def test_siblings(self):
        listing = ["Gun_BaseColor.png", "Gun_Roughness.png", "Gun_Metallic.png", "Gun_Normal.png", "Gun_AO.png", "Other_Roughness.png"]
        found = texset.sibling_maps(os.path.join("tex", "Gun_BaseColor.png"), listing)
        self.assertEqual(found['rough'], (os.path.join("tex", "Gun_Roughness.png"), -1))
        self.assertEqual(found['metal'][0], os.path.join("tex", "Gun_Metallic.png"))
        self.assertEqual(found['ao'][0], os.path.join("tex", "Gun_AO.png"))

        found = texset.sibling_maps("Gun_BaseColor.png", ["Gun_BaseColor.png", "Gun_ORM.png"])
        self.assertEqual(found, {'ao': ("Gun_ORM.png", 0), 'rough': ("Gun_ORM.png", 1), 'metal': ("Gun_ORM.png", 2)})

        self.assertEqual(texset.sibling_maps("plain.png", ["plain_roughness.png"]), {})  # no color suffix

    def test_rvmat_parses_and_damage(self):
        params = texset.material_params('METAL', "a_nohq.paa", "a_smdi.paa", texset.procedural((1, 1, 1, 1), "AS"))
        for level in (None, 'damage', 'destruct'):
            values = params if level is None else texset.damage_params(params, 'METAL', level)
            text = texset.rvmat_text(values)
            parse(text, True)
            self.assertEqual(text.count("class Stage"), 7)

        damaged = texset.damage_params(params, 'METAL', 'damage')
        self.assertEqual(damaged['stages'][2][0], "dz\\characters\\data\\generic_damage_mc.paa")
        self.assertLess(damaged['specular'][0], params['specular'][0])

        glass = texset.rvmat_text(texset.glass_params("n.paa"))
        self.assertIn('renderFlags[] = {"noZwrite"};', glass)
        parse(glass, True)

    def test_health_levels(self):
        levels = texset.health_levels(["a\\b.rvmat", "a\\b.rvmat", "a\\c.rvmat"])
        self.assertTrue(levels.startswith('{1.0, {"a\\b.rvmat", "a\\c.rvmat"}}'))
        self.assertIn('"a\\b_destruct.rvmat"', levels)
        self.assertEqual(texset.health_levels([]), "")


class ToolsTest(unittest.TestCase):
    def test_library_folders(self):
        text = '"libraryfolders"\n{\n "0"\n {\n  "path"  "C:\\\\Program Files (x86)\\\\Steam"\n }\n "1" { "path" "/mnt/games/Steam" }\n}'
        self.assertEqual(dayz_tools.parse_library_folders(text), ["C:\\Program Files (x86)\\Steam", "/mnt/games/Steam"])

    def test_normalize_install(self):
        with tempfile.TemporaryDirectory() as root:
            exe = os.path.join(root, "Bin", "Binarize", "binarize.exe")
            os.makedirs(os.path.dirname(exe))
            open(exe, "w").close()

            for picked in (root, os.path.join(root, "Bin"), os.path.dirname(exe), exe):
                self.assertEqual(dayz_tools.normalize_install(picked, (dayz_tools.TOOLS_MARKER,)), os.path.normpath(root))

            self.assertEqual(dayz_tools.normalize_install(tempfile.gettempdir(), (dayz_tools.TOOLS_MARKER,)), "")

    def test_addon_builder_args(self):
        args = dayz_tools.addon_builder_args("S", "D", "Mod\\x", "P:\\", tools="T", temp="X", sign_key="K", binarize=False)
        self.assertEqual(args, ["S", "D", "-toolsDirectory=T", "-clear", "-packonly", "-prefix=Mod\\x", "-project=P:\\", "-temp=X", "-sign=K"])

    def test_build_errors_skip_wine_noise(self):
        output = "MESA-EGL: warning: egl: failed to create dri2 screen\n[ERROR]: Cannot open x.p3d\nBuild finished, 0 errors"
        self.assertEqual(dayz_tools.build_errors(output), ["[ERROR]: Cannot open x.p3d"])

    def test_include_list(self):
        args = dayz_tools.addon_builder_args("S", "D", "Mod\\x", "P:\\", include="I")
        self.assertEqual(args[-1], "-include=I")
        self.assertIn("*.rvmat", dayz_tools.INCLUDE_PATTERNS)
        self.assertIn("*.paa", dayz_tools.INCLUDE_PATTERNS)

    def test_pbo_entries(self):
        import struct
        blob = b"\0" + struct.pack("<5I", 0x56657273, 0, 0, 0, 0) + b"prefix\0Mod\\x\0\0"
        files = [("a.p3d", b"ODOL....."), ("data\\b.rvmat", b"ambient[]")]
        for name, body in files:
            blob += name.encode() + b"\0" + struct.pack("<5I", 0, len(body), 0, 0, len(body))
        blob += b"\0" + struct.pack("<5I", 0, 0, 0, 0, 0)
        blob += b"".join(body for _name, body in files) + b"\0" + b"x" * 20

        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "x.pbo")
            with open(path, "wb") as file:
                file.write(blob)
            self.assertEqual(dayz_tools.pbo_entries(path), [("a.p3d", 9, b"ODOL"), ("data\\b.rvmat", 9, b"ambi")])

    @unittest.skipIf(os.name == "nt", "Wine path mapping only applies outside Windows")
    def test_win_path(self):
        self.assertEqual(dayz_tools.win_path("/mnt/P/Mod"), "Z:\\mnt\\P\\Mod")

        with tempfile.TemporaryDirectory() as prefix:
            work = os.path.join(prefix, "work", "P")
            os.makedirs(os.path.join(work, "Mod"))
            devices = os.path.join(prefix, "dosdevices")
            os.makedirs(devices)
            os.symlink(work, os.path.join(devices, "p:"))
            os.symlink("/", os.path.join(devices, "z:"))
            os.symlink("/dev/sda", os.path.join(devices, "p::"))  # raw device, ignored

            mappings = dayz_tools.drive_mappings(prefix)
            self.assertEqual([letter for letter, _path in mappings], ["P", "Z"])
            self.assertEqual(dayz_tools.win_path(os.path.join(work, "Mod"), mappings), "P:\\Mod")
            self.assertEqual(dayz_tools.win_path(work, mappings), "P:\\")
            self.assertTrue(dayz_tools.win_path(prefix, mappings).startswith("Z:\\"))


if __name__ == "__main__":
    unittest.main()
