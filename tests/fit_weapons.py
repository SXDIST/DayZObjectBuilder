"""
End to end test of the Weapon kind of the DayZ tab, on procedurally built weapons:

    blender -b -noaudio --factory-startup --python tests/fit_weapons.py

Needs the unpacked vanilla data under the project root (/mnt/sdt_work/P, or DZOB_PROJECT_ROOT, with P:\\DZ\\weapons):
the weapon parts of the vanilla library are built from it first (into the normal library folder, only when missing;
DZOB_REBUILD_LIBRARY=1 rebuilds them) and their output is checked against what vanilla is known to have.

Then an AK-like rifle (receiver, barrel, gas tube, grip, a magazine, a stock and a scope, drawn along Blender Y in
centimetres, as a downloaded model often is) gets its template suggested by name, is checked and created into a
uniquely named mod under the project root, and everything is read back: the P3Ds with the fit reader and the add-on's
importer (LOD types, Memory points, magazine proxy, the separated magazine, stock and optic), config.cpp and model.cfg
with the add-on's config parser. A knife does the same through the melee path. The mod folder is removed afterwards
(DZOB_KEEP_OUTPUT=1 keeps it).

Without the vanilla data the test is skipped: a skipped run is NOT a verified one.
"""


import os
import sys
import math
import uuid
import shutil
import unittest

import bpy
import addon_utils


REPO_ROOT = os.getcwd()


def enable_addon():
    sys.path.insert(0, REPO_ROOT)
    addon_utils.enable("DZObjectBuilder", default_set=True, persistent=False)
    return bpy.context.preferences.addons["DZObjectBuilder"].preferences


def project_root():
    for candidate in (os.environ.get("DZOB_PROJECT_ROOT", ""), "/mnt/sdt_work/P", "P:\\"):
        if candidate and os.path.isdir(os.path.join(candidate, "DZ", "weapons")) and os.access(candidate, os.W_OK):
            return candidate
    return ""


def material(name, color):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = color
    mat.use_nodes = True
    bsdf = next(node for node in mat.node_tree.nodes if node.type == 'BSDF_PRINCIPLED')
    bsdf.inputs["Base Color"].default_value = color
    return mat


def box(name, lo, hi, mat):
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    verts = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (4, 7, 3, 0)]
    return mesh_object(name, verts, faces, mat)


def cylinder(name, centre, radius, length, mat, axis='Y', segments=16):
    """Closed cylinder along Blender Y (or Z) starting at centre."""

    cx, cy, cz = centre
    verts = []
    for end in (0.0, length):
        for i in range(segments):
            a = 2 * math.pi * i / segments
            u, v = radius * math.cos(a), radius * math.sin(a)
            verts.append((cx + u, cy + end, cz + v) if axis == 'Y' else (cx + u, cy + v, cz + end))
    faces = [tuple(range(segments))[::-1], tuple(range(segments, 2 * segments))]
    for i in range(segments):
        j = (i + 1) % segments
        faces.append((i, j, segments + j, segments + i))
    return mesh_object(name, verts, faces, mat)


def mesh_object(name, verts, faces, mat):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    mesh.uv_layers.new(name="UVMap")
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def make_rifle():
    """AK-like rifle in centimetres along Blender +Y (muzzle at +Y), up is +Z. Returns the parts."""

    metal = material("AKM_Metal", (0.15, 0.15, 0.16, 1))
    wood = material("AKM_Wood", (0.45, 0.25, 0.1, 1))
    S = 100.0
    parts = [
        box("AKM_receiver", (-1.6, -20, 5), (1.6, 12, 12), metal),
        cylinder("AKM_barrel", (0, 12, 10), 1.1, 42, metal),
        cylinder("AKM_gastube", (0, 12, 13.2), 0.9, 20, metal),
        box("AKM_handguard", (-2.2, 12, 6.5), (2.2, 30, 12.5), wood),
        box("AKM_grip", (-1.4, -16, -6), (1.4, -10, 5), wood),
        box("AKM_Magazine", (-1.3, -6, -15), (1.3, 3, 5), metal),
        box("AKM_Stock", (-2.0, -58, -1), (2.0, -20, 10), wood),
        cylinder("AKM_Scope", (0, -12, 18), 2.0, 22, metal),
        box("AKM_ScopeMount", (-1.0, -8, 12), (1.0, 2, 16), metal),
    ]
    for obj in parts:
        for vertex in obj.data.vertices:
            vertex.co /= S
        obj.scale = (S, S, S)  # imported in centimetres with a scale, like many FBX files
    bpy.context.view_layer.update()
    for obj in parts:
        bpy.context.view_layer.objects.active = obj
    return parts


def make_knife():
    steel = material("Knife_Blade", (0.7, 0.7, 0.72, 1))
    grip = material("Knife_Handle", (0.1, 0.1, 0.1, 1))
    blade = mesh_object("Knife_Blade",
                        [(-0.002, 0.0, 0.0), (0.002, 0.0, 0.0), (0.002, 0.17, 0.0), (-0.002, 0.17, 0.0),
                         (-0.002, 0.0, 0.03), (0.002, 0.0, 0.03), (0.0, 0.17, 0.012), (0.0, 0.2, 0.0)],
                        [(0, 3, 2, 1), (0, 1, 5, 4), (1, 2, 6, 5), (4, 5, 6), (0, 4, 6, 3), (3, 6, 7), (2, 7, 6), (2, 3, 7)], steel)
    handle = box("Knife_Handle", (-0.012, -0.12, -0.005), (0.012, 0.0, 0.03), grip)
    return [blade, handle]


def mark_import(objects, batch):
    for obj in objects:
        obj["dayz_clothing_import_batch"] = batch
        obj["dayz_source_folder"] = ""


@unittest.skipUnless(project_root(), "no vanilla data (P:\\DZ\\weapons) under the project root: NOT verified")
class WeaponTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prefs = enable_addon()
        cls.root = project_root()
        cls.prefs.project_root = cls.root
        cls.mod = "DZOBTestWeapons_" + uuid.uuid4().hex[:8]
        cls.mod_dir = os.path.join(cls.root, cls.mod)

        from DZObjectBuilder.fit import library
        library.load_builders()
        library.set_paths(cache=library.cache_dir(), root=cls.root)
        keys = ["weapons", "weapon_hitpoints", "weapon_optics", "weapon_special_lods"]
        results = library.build(keys, force=bool(os.environ.get("DZOB_REBUILD_LIBRARY")))
        failed = {key: error for key, error in results.items() if error}
        if failed:
            raise RuntimeError("vanilla library failed: %s" % failed)

    @classmethod
    def tearDownClass(cls):
        if os.environ.get("DZOB_KEEP_OUTPUT"):
            print("Kept:", cls.mod_dir)
            return
        shutil.rmtree(cls.mod_dir, ignore_errors=True)

    def setUp(self):
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        for col in list(bpy.data.collections):
            bpy.data.collections.remove(col)
        project = bpy.context.scene.dzob_project
        project.kind = 'WEAPON'
        project.mod_name = self.mod
        project.convert_paa = False
        project.class_name = ""
        project.display_name = ""
        project.description = ""

    def parse(self, path):
        from DZObjectBuilder.io import config
        tokens = config.wrap(config.tokenize_file(path), "root")
        return config.parse(tokens)

    # ------------------------------------------------------------------------------- library

    def test_library(self):
        from DZObjectBuilder.fit import library
        from DZObjectBuilder.fit import p3d as P
        from DZObjectBuilder.fit import vanilla_weapons as VW

        templates = library.load_json("weapon_templates.json", key="weapons")
        firearms = [name for name, entry in templates.items() if not entry['category'].startswith('melee')]
        melee = [name for name, entry in templates.items() if entry['category'].startswith('melee')]
        print("\nLibrary: %d firearms, %d melee" % (len(firearms), len(melee)))
        self.assertGreaterEqual(len(firearms), 60)
        self.assertGreaterEqual(len(melee), 20)

        akm = templates["AKM"]
        self.assertEqual(akm['category'], 'rifle')
        self.assertEqual(akm['chain'][:2], ["AKM", "AKM_Base"])
        self.assertIn('usti hlavne', akm['memory'])
        self.assertIn('magazine_seat', akm)
        self.assertIn('bolt', akm['regions'])
        self.assertGreater(len(akm['surface']), 500)
        items = {item['kind']: item['class'] for item in akm['proxy_items'].values()}
        self.assertEqual(items.get('buttstock'), "AK_WoodBttstck")
        self.assertEqual(items.get('handguard'), "AK_WoodHndgrd")
        self.assertEqual(items.get('optic'), "PSO1Optic")
        self.assertEqual(items.get('muzzle'), "AK_Suppressor")
        self.assertEqual(templates["Glock19"]['category'], 'pistol')
        self.assertTrue(templates["CombatKnife"]['category'].startswith('melee_blade'))

        hitpoints = library.load_json("weapon_hitpoints.json", key="weapon_hitpoints")
        self.assertEqual(hitpoints.get("AKM"), 300)
        self.assertEqual(VW.hitpoints(["AKM_Copy", "AKM"]), 300)

        optics = library.load_json("optics_vanilla.json", key="weapon_optics")
        self.assertIn("ACOGOptic", optics)
        self.assertIn("opticsZoomInit", optics["ACOGOptic"]["OpticsInfo"]["values"])

        model, info = VW.special_lods()
        self.assertEqual([P.lod_type(lod.resolution) for lod in model.lods], ['GEOMETRY', 'MEMORY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY'])
        memory = VW.special_lod('MEMORY')
        self.assertIn('usti hlavne', [s.name for s in memory.selections])
        low, high = info['reference_min'], info['reference_max']
        self.assertGreater(high[0] - low[0], 0.4)  # an assault rifle body without proxies, Blender axes

    # -------------------------------------------------------------------------------- firearm

    def test_create_rifle(self):
        from DZObjectBuilder.fit import p3d as P

        scene = bpy.context.scene
        project = scene.dzob_project
        settings = scene.dzob_weapon
        parts = make_rifle()
        mark_import(parts, "dzob_test_rifle")
        project.source = parts[0]
        project.model_name = "test_rifle"
        project.display_name = 'Test "AK" Rifle'
        project.description = "A rifle made by the test"
        settings.kind = 'FIREARM'

        # 2. Suggest: the object names say AKM
        self.assertIn('FINISHED', bpy.ops.dzob.weapon_suggest())
        self.assertEqual(settings.template, "AKM")

        # 3. Check: magazine and attachments found, colored on the model
        self.assertIn('FINISHED', bpy.ops.dzob.fit_check())
        lines = [(line.level, line.text) for line in project.check_lines]
        print("\nCheck:\n  " + "\n  ".join("%s %s" % line for line in lines))
        self.assertFalse([text for level, text in lines if level == 'ERROR'])
        self.assertTrue(any(text.startswith("Magazine: separated") for _level, text in lines))
        self.assertTrue(any(text.startswith("Attachments:") and "stock" in text for _level, text in lines))
        self.assertTrue(any(col.get('dzob_check') for col in bpy.data.collections))

        # 4. Create
        self.assertIn('FINISHED', bpy.ops.dzob.weapon_create())
        print("Result:", project.last_message)
        self.assertFalse(any(col.get('dzob_check') for col in bpy.data.collections))
        folder = os.path.join(self.mod_dir, "test_rifle")
        path = os.path.join(folder, "test_rifle.p3d")
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(scene.get("dzob_last_p3d_WEAPON"), path)

        model = P.read_p3d(path)
        types = [P.lod_type(lod.resolution) for lod in model.lods]
        for kind in ('RESOLUTION', 'GEOMETRY', 'MEMORY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY'):
            self.assertIn(kind, types)
        visual = model.lods[types.index('RESOLUTION')]
        names = [s.name for s in visual.selections]
        self.assertIn('camo', names)
        self.assertTrue(any(name.lower().startswith('proxy:') and 'magazine' in name.lower() for name in names))
        memory = model.lods[types.index('MEMORY')]
        mem_names = [s.name for s in memory.selections]
        for point in ('usti hlavne', 'konec hlavne', 'eye', 'boundingbox_min', 'boundingbox_max'):
            self.assertIn(point, mem_names)
        # the muzzle of the fitted weapon points to -X as in vanilla, length about 0.9 m
        proxy_points = {i for sel in visual.selections if sel.name.lower().startswith('proxy:') for i, w in enumerate(sel.point_weights) if w}
        xs = [p[0] for i, p in enumerate(visual.points) if i not in proxy_points]
        self.assertGreater(max(xs) - min(xs), 0.6)
        muzzle = memory.points[memory.selections[mem_names.index('usti hlavne')].point_weights.index(1)]
        self.assertLess(muzzle[0], min(xs) + 0.05)
        geometry = model.lods[types.index('GEOMETRY')]
        self.assertGreater(sum(geometry.mass or [0]), 1.0)  # the vanilla Geometry mass, or the AKM config weight

        # separated magazine, stock and optic with its 2D eyepiece
        for extra in ("test_rifle_mag.p3d", "test_rifle_buttstock.p3d", "test_rifle_optic.p3d"):
            self.assertTrue(os.path.isfile(os.path.join(folder, extra)), extra)
            extra_types = [P.lod_type(lod.resolution) for lod in P.read_p3d(os.path.join(folder, extra)).lods]
            self.assertIn('GEOMETRY', extra_types)
            self.assertIn('MEMORY', extra_types)
        self.assertTrue(os.path.isfile(os.path.join(folder, "test_rifle_optic_view.p3d")))

        # configs parse with the add-on's own parser
        cfg = self.parse(os.path.join(folder, "config.cpp"))
        self.assertIsNotNone(cfg.get_class("root/CfgPatches/test_rifle"))
        self.assertIsNotNone(cfg.get_class("root/CfgWeapons/test_rifle"))
        self.assertIsNotNone(cfg.get_class("root/CfgMagazines/test_rifle_Mag"))
        self.assertIsNotNone(cfg.get_class("root/CfgVehicles/test_rifle_buttstock"))
        self.assertIsNotNone(cfg.get_class("root/CfgVehicles/test_rifle_optic/OpticsInfo"))
        self.assertIsNotNone(cfg.get_class("root/CfgWeapons/test_rifle/DamageSystem/GlobalHealth/Health"))
        with open(os.path.join(folder, "config.cpp"), encoding="utf8") as file:
            text = file.read()
        self.assertIn("class test_rifle: AKM", text)
        self.assertIn('model = "\\%s\\test_rifle\\test_rifle.p3d";' % self.mod, text)
        self.assertIn("displayName = \"Test 'AK' Rifle\";", text)
        self.assertIn('descriptionShort = "A rifle made by the test";', text)
        self.assertIn("hitpoints = 300;", text)
        mcfg = self.parse(os.path.join(folder, "model.cfg"))
        self.assertIsNotNone(mcfg.get_class("root/CfgSkeletons/test_rifle_skeleton"))
        self.assertIsNotNone(mcfg.get_class("root/CfgModels/test_rifle"))
        self.assertIsNotNone(mcfg.get_class("root/CfgModels/test_rifle_mag"))

        # The add-on's own importer reads it back
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        self.assertIn('FINISHED', bpy.ops.dzob.import_p3d(filepath=path))
        reread = [obj for obj in scene.objects if obj.type == 'MESH' and obj.a3ob_properties_object.is_a3_lod]
        self.assertGreaterEqual(len(reread), 5)

    # ---------------------------------------------------------------------------------- melee

    def test_create_knife(self):
        from DZObjectBuilder.fit import p3d as P

        scene = bpy.context.scene
        project = scene.dzob_project
        settings = scene.dzob_weapon
        parts = make_knife()
        mark_import(parts, "dzob_test_knife")
        project.source = parts[0]
        project.model_name = "test_knife"
        settings.kind = 'MELEE'
        settings.template = "CombatKnife"
        self.assertEqual(settings.template, "CombatKnife")

        self.assertIn('FINISHED', bpy.ops.dzob.fit_check())
        lines = [(line.level, line.text) for line in project.check_lines]
        self.assertFalse([text for level, text in lines if level == 'ERROR'], lines)

        self.assertIn('FINISHED', bpy.ops.dzob.weapon_create())
        folder = os.path.join(self.mod_dir, "test_knife")
        path = os.path.join(folder, "test_knife.p3d")
        types = [P.lod_type(lod.resolution) for lod in P.read_p3d(path).lods]
        for kind in ('RESOLUTION', 'GEOMETRY', 'MEMORY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY'):
            self.assertIn(kind, types)
        cfg = self.parse(os.path.join(folder, "config.cpp"))
        self.assertIsNotNone(cfg.get_class("root/CfgVehicles/test_knife"))
        with open(os.path.join(folder, "config.cpp"), encoding="utf8") as file:
            self.assertIn("class test_knife: CombatKnife", file.read())
        self.assertIsNotNone(self.parse(os.path.join(folder, "model.cfg")).get_class("root/CfgModels/test_knife"))

        # Suggest by shape (no telling name): some blade
        for obj in parts:
            obj.name = "Part"
        self.assertIn('FINISHED', bpy.ops.dzob.weapon_suggest())
        from DZObjectBuilder.fit import library
        entry = library.load_json("weapon_templates.json")[settings.template]
        print("\nKnife suggested by shape:", settings.template, entry['category'])
        self.assertTrue(entry['category'].startswith('melee'))


if __name__ == "__main__":
    result = unittest.main(argv=[sys.argv[0]] + sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [sys.argv[0]], exit=False).result
    if result.skipped:
        print("\n" + "!" * 70 + "\nSKIPPED: the weapon kind was NOT verified (%s)\n" % result.skipped[0][1] + "!" * 70)
    sys.exit(0 if result.wasSuccessful() else 1)
