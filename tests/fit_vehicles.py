"""
End to end test of the Vehicle kind of the DayZ tab, on procedurally built models:

    blender -b -noaudio --factory-startup --python tests/fit_vehicles.py

The vanilla car and motorbike templates are built for real from the vanilla data under the project root
(/mnt/sdt_work/P, or DZOB_PROJECT_ROOT) into a temporary library folder: the configs and binarized models of
P:\\DZ\\vehicles\\wheeled and \\singletrack and the vanilla vehicle scripts under P:\\scripts\\4_World.

A boxy car (4 separate wheels, a steering wheel, two seats, headlights) is fitted to the Niva and a simple
motorbike (2 wheels, handlebar, fork, headlight, seat) to the vanilla Motorbike_02. Both are checked and created
into a uniquely named mod under the project root (removed afterwards) and read back: the P3D with the fit reader
and the add-on's importer (LOD types, Memory points), config.cpp and model.cfg with the add-on's config parser,
and the vehicle script. "Show Rider" then seats the vanilla rider (the add-on's master rig with the vanilla
steering clip) on the motorbike, and the hands must land on the grips.

Without the vanilla data everything skips (and says so): a skipped run is not a verified one. The models are
built from simple shapes in the test; the motorbike takes its proportions from the template built on this
machine (nothing from the game is stored in the repository).
"""


import math
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
import uuid

import bpy
import addon_utils


REPO_ROOT = os.getcwd()


def enable_addon():
    sys.path.insert(0, REPO_ROOT)
    addon_utils.enable("DZObjectBuilder", default_set=True, persistent=False)
    return bpy.context.preferences.addons["DZObjectBuilder"].preferences


def project_root():
    for candidate in (os.environ.get("DZOB_PROJECT_ROOT", ""), "/mnt/sdt_work/P", "P:\\"):
        if candidate and os.path.isdir(candidate) and os.access(candidate, os.W_OK):
            return candidate
    return ""


def has_vanilla(root):
    return bool(root) and os.path.isdir(os.path.join(root, "DZ", "vehicles", "wheeled")) and os.path.isdir(os.path.join(root, "scripts"))


# ------------------------------------------------------------------------------------------ models

def material(name, color):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = color
    return mat


def _object(name, build, mat, collection=None):
    import bmesh
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    build(bm)
    bm.to_mesh(mesh)
    bm.free()
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    (collection or bpy.context.scene.collection).objects.link(obj)
    return obj


def box(name, lo, hi, mat, batch, dense=False):
    """An axis aligned box from P3D corners (x side, y up, z front -) as a Blender object. dense: subdivided to a
    few centimetres, as a real model is (the motorbike fit reads the seat profile from the vertices)."""
    import bmesh
    from mathutils import Matrix

    lo_b = (lo[0], lo[2], lo[1])
    hi_b = (hi[0], hi[2], hi[1])
    centre = [(a + b) * 0.5 for a, b in zip(lo_b, hi_b)]
    size = [b - a for a, b in zip(lo_b, hi_b)]

    def build(bm):
        bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation(centre) @ Matrix.Diagonal((*size, 1.0)))
        if dense:
            bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=max(1, int(max(size) / 0.025)), use_grid_fill=True)

    obj = _object(name, build, mat)
    obj["dayz_clothing_import_batch"] = batch
    return obj


def wheel(name, centre, radius, width, mat, batch, segments=32):
    """A tyre with the axis across (P3D x), centre in P3D coordinates."""
    import bmesh
    from mathutils import Matrix

    def build(bm):
        bmesh.ops.create_cone(bm, cap_ends=True, segments=segments, radius1=radius, radius2=radius, depth=width,
                              matrix=Matrix.Translation((centre[0], centre[2], centre[1])) @ Matrix.Rotation(math.pi / 2, 4, 'Y'))

    obj = _object(name, build, mat)
    obj["dayz_clothing_import_batch"] = batch
    return obj


def ring(name, centre, radius, minor, tilt, mat, batch):
    """A steering wheel: a torus facing the driver (tilted back by tilt radians), P3D centre."""
    import bmesh
    from mathutils import Matrix

    def build(bm):
        segments, sides = 32, 8
        verts = []
        for i in range(segments):
            a = 2 * math.pi * i / segments
            row = []
            for j in range(sides):
                b = 2 * math.pi * j / sides
                r = radius + minor * math.cos(b)
                row.append(bm.verts.new((r * math.cos(a), r * math.sin(a), minor * math.sin(b))))
            verts.append(row)
        for i in range(segments):
            for j in range(sides):
                bm.faces.new((verts[i][j], verts[(i + 1) % segments][j], verts[(i + 1) % segments][(j + 1) % sides], verts[i][(j + 1) % sides]))
        bmesh.ops.transform(bm, verts=bm.verts, matrix=Matrix.Translation((centre[0], centre[2], centre[1])) @ Matrix.Rotation(math.pi / 2 - tilt, 4, 'X'))

    obj = _object(name, build, mat)
    obj["dayz_clothing_import_batch"] = batch
    return obj


def car(batch="test_car"):
    """A 4.2 m boxy car in P3D coordinates (front on -z, driver on +x). Returns the body object (the Model field)."""
    paint = material("Car_Paint", (0.2, 0.35, 0.25, 1))
    rubber = material("Car_Tyre", (0.05, 0.05, 0.05, 1))
    glass = material("Car_Headlight", (0.9, 0.9, 0.8, 1))
    seat = material("Car_Seat", (0.3, 0.2, 0.15, 1))
    body = box("Car_Body", (-0.85, 0.35, -2.1), (0.85, 0.95, 2.1), paint, batch)
    box("Car_Cabin", (-0.78, 0.95, -0.6), (0.78, 1.45, 1.0), paint, batch)
    for x in (0.78, -0.78):
        for z in (-1.3, 1.3):
            wheel("Car_Wheel_%s_%s" % ("L" if x > 0 else "R", "F" if z < 0 else "B"), (x, 0.34, z), 0.34, 0.22, rubber, batch)
    ring("Car_SteeringWheel", (0.38, 1.05, -0.35), 0.19, 0.02, math.radians(25), seat, batch)
    for x in (0.4, -0.4):
        box("Car_Seat_%s" % ("L" if x > 0 else "R"), (x - 0.25, 0.6, 0.0), (x + 0.25, 0.75, 0.5), seat, batch)
        box("Car_Back_%s" % ("L" if x > 0 else "R"), (x - 0.25, 0.7, 0.5), (x + 0.25, 1.3, 0.6), seat, batch)
        box("Car_Headlight_%s" % ("L" if x > 0 else "R"), (x * 1.5 - 0.09, 0.66, -2.13), (x * 1.5 + 0.09, 0.84, -2.1), glass, batch)
    # doors and hood as separate pieces: they become parts on proxies that open
    box("Car_Door_L", (0.85, 0.45, -0.6), (0.88, 1.3, 0.4), paint, batch)
    box("Car_Door_R", (-0.88, 0.45, -0.6), (-0.85, 1.3, 0.4), paint, batch)
    box("Car_Hood", (-0.8, 0.95, -2.05), (0.8, 0.98, -0.65), paint, batch)
    return body


def motorbike(template, batch="test_moto"):
    """A simple motorbike in P3D coordinates, with the proportions of the vanilla template (wheels, grips, seat).
    Returns the frame object (the Model field)."""
    paint = material("Moto_Paint", (0.6, 0.1, 0.1, 1))
    rubber = material("Moto_Tyre", (0.05, 0.05, 0.05, 1))
    metal = material("Moto_Metal", (0.6, 0.6, 0.6, 1))
    lamp = material("Moto_Headlight", (0.9, 0.9, 0.8, 1))
    w1 = template['wheels']['1']; w2 = template['wheels']['2']
    r1 = template['wheel_visual']['1']['radius']; r2 = template['wheel_visual']['2']['radius']
    grip = template['grip']; seat = template['seat']
    wheel("Moto_Wheel_F", (0.0, w1[1], w1[2]), r1, max(template['wheel_visual']['1']['width'], 0.09), rubber, batch)
    wheel("Moto_Wheel_R", (0.0, w2[1], w2[2]), r2, max(template['wheel_visual']['2']['width'], 0.11), rubber, batch)
    gx, gy, gz = abs(grip[0]), grip[1], grip[2]
    # handlebar: a tube across, a little wider than the grips
    import bmesh
    from mathutils import Matrix

    def bar(bm):
        bmesh.ops.create_cone(bm, cap_ends=True, segments=12, radius1=0.016, radius2=0.016, depth=2 * (gx + 0.04),
                              matrix=Matrix.Translation((0.0, gz, gy)) @ Matrix.Rotation(math.pi / 2, 4, 'Y'))
    obj = _object("Moto_Handlebar", bar, metal)
    obj["dayz_clothing_import_batch"] = batch
    # fork: on each side a slider at the wheel (front suspension) and a tube up to below the handlebar, both on the
    # steering axis (front hub to the handlebar clamp)
    def on_axis(y):
        return w1[2] + (y - w1[1]) * (gz - w1[2]) / (gy - w1[1])

    def tube(name, p0, p1, radius):
        b0 = (p0[0], p0[2], p0[1]); b1 = (p1[0], p1[2], p1[1])
        mid = [(a + b) * 0.5 for a, b in zip(b0, b1)]
        angle = math.atan2(b1[1] - b0[1], b1[2] - b0[2])

        def build(bm):
            bmesh.ops.create_cone(bm, cap_ends=True, segments=10, radius1=radius, radius2=radius, depth=math.dist(b0, b1),
                                  matrix=Matrix.Translation(mid) @ Matrix.Rotation(-angle, 4, 'X'))
        obj = _object(name, build, metal)
        obj["dayz_clothing_import_batch"] = batch

    knee = w1[1] + r1 + 0.05
    for x in (0.09, -0.09):
        side = "L" if x > 0 else "R"
        tube("Moto_Slider_" + side, (x, w1[1], w1[2]), (x, knee, on_axis(knee)), 0.028)
        tube("Moto_Fork_" + side, (x, knee - 0.03, on_axis(knee - 0.03)), (x, gy - 0.08, on_axis(gy - 0.08)), 0.02)
    box("Moto_Headlight", (-0.08, gy - 0.25, gz - 0.2), (0.08, gy - 0.09, gz - 0.12), lamp, batch)
    frame = box("Moto_Engine", (-0.15, w1[1] - 0.02, w1[2] + r1 + 0.1), (0.15, seat[1] - 0.22, w2[2] - r2 - 0.05), metal, batch, dense=True)
    box("Moto_Tank", (-0.14, seat[1] - 0.22, gz + 0.05), (0.14, seat[1] + 0.08, seat[2] - 0.2), paint, batch, dense=True)
    box("Moto_Seat", (-0.13, seat[1] - 0.22, seat[2] - 0.2), (0.13, seat[1], w2[2] + 0.1), paint, batch, dense=True)
    box("Moto_Fender", (-0.08, w2[1] + r2 + 0.03, w2[2] - 0.1), (0.08, w2[1] + r2 + 0.06, w2[2] + r2 + 0.05), paint, batch, dense=True)
    box("Moto_TailLight", (-0.05, w2[1] + r2 + 0.06, w2[2] + r2 - 0.02), (0.05, w2[1] + r2 + 0.12, w2[2] + r2 + 0.05), lamp, batch)
    box("Moto_SwingArm", (0.1, w2[1] - 0.03, (w1[2] + w2[2]) * 0.5 + 0.15), (0.13, w2[1] + 0.03, w2[2] + 0.02), metal, batch)
    return frame


# ------------------------------------------------------------------------------------------ test

class VehicleKindTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        cls.prefs = enable_addon()
        cls.temp = tempfile.mkdtemp(prefix="dzob_vehicles_test_")
        cls.root = project_root() or os.path.join(cls.temp, "P")
        os.makedirs(cls.root, exist_ok=True)
        cls.prefs.project_root = cls.root
        cls.mod = "DZOBTestVehicle_" + uuid.uuid4().hex[:8]
        cls.vanilla = has_vanilla(cls.root)

        from DZObjectBuilder.fit import library
        cls.saved_paths = dict(library._OVERRIDE)
        library.set_paths(cache=os.path.join(cls.temp, "library"), root=cls.root)
        library.load_builders()
        cls.built = {}
        if cls.vanilla:
            started = time.time()
            results = library.build(["vehicles", "motorbikes"], force=True)
            print("vehicle templates built in %.1f s: %s" % (time.time() - started, results))
            cls.built = {key: not error for key, error in results.items()}
        else:
            print("\n" + "!" * 78 + "\nNO VANILLA DATA under %s: every vehicle test is SKIPPED,\n"
                  "nothing of the Vehicle kind is verified.\n" % cls.root + "!" * 78)

    @classmethod
    def tearDownClass(cls):
        from DZObjectBuilder.fit import library
        library._OVERRIDE.clear()
        library._OVERRIDE.update(cls.saved_paths)
        if not os.environ.get("DZOB_KEEP_TEST_OUTPUT"):
            shutil.rmtree(os.path.join(cls.root, cls.mod), ignore_errors=True)
            shutil.rmtree(cls.temp, ignore_errors=True)

    def setUp(self):
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        for collection in list(bpy.data.collections):
            bpy.data.collections.remove(collection)
        project = bpy.context.scene.dzob_project
        project.kind = 'VEHICLE'
        project.mod_name = self.mod
        project.convert_paa = False
        project.class_name = ""
        project.display_name = ""
        project.description = ""

    # ---------------------------------------------------------------- helpers

    def parse(self, path):
        from DZObjectBuilder.io import config
        tokens = config.wrap(config.tokenize_file(path), "root")
        return config.parse(tokens)

    def check_lines(self):
        try:
            bpy.ops.dzob.fit_check()
        except RuntimeError:
            pass  # an operator that reports an error raises in a script; the lines say which
        lines = [(line.level, line.text) for line in bpy.context.scene.dzob_project.check_lines]
        print("\nCheck:\n  " + "\n  ".join("%s %s" % line for line in lines))
        self.assertFalse([text for level, text in lines if level == 'ERROR'], lines)
        return lines

    def read_model(self, path):
        from DZObjectBuilder.fit import p3d as P
        model = P.read_p3d(path)
        special = {P.lod_type(lod.resolution): lod for lod in model.lods if P.lod_type(lod.resolution) != 'RESOLUTION'}
        visual = [lod for lod in model.lods if P.lod_type(lod.resolution) == 'RESOLUTION']
        return special, visual

    def selections(self, lod):
        return {s.name.lower() for s in lod.selections}

    def reimport(self, path):
        before = set(bpy.data.objects)
        self.assertIn('FINISHED', bpy.ops.dzob.import_p3d(filepath=path))
        return [obj for obj in bpy.data.objects if obj not in before and obj.type == 'MESH' and obj.a3ob_properties_object.is_a3_lod]

    def need(self, key):
        if not self.vanilla:
            self.skipTest("no vanilla data")
        if not self.built.get(key):
            self.fail("the vanilla library part %s was not built" % key)

    # ---------------------------------------------------------------- tests

    def test_template_list(self):
        self.need("vehicles")
        self.need("motorbikes")
        from DZObjectBuilder.ui import kind_vehicle
        rows = kind_vehicle.template_items(bpy.context.scene.dzob_vehicle, bpy.context)
        names = [row[0] for row in rows]
        print("Templates:", names)
        for wanted in ("OffroadHatchback", "CivilianSedan", "Hatchback_02", "Sedan_02", "Offroad_02", "Motorbike_02_ColorBase", "Motorbike_01_ColorBase"):
            self.assertIn(wanted, names)
        scene = bpy.context.scene
        scene.dzob_vehicle.template = 'Motorbike_02_ColorBase'
        self.assertEqual(kind_vehicle.KIND.create_label(bpy.context), "Create Motorbike")
        scene.dzob_vehicle.template = 'OffroadHatchback'
        self.assertEqual(kind_vehicle.KIND.create_label(bpy.context), "Create Vehicle")

    def test_create_car(self):
        self.need("vehicles")
        scene = bpy.context.scene
        project = scene.dzob_project
        project.source = car()
        project.model_name = "test_car"
        project.display_name = 'Test "Car"'
        project.description = "A test car"
        scene.dzob_vehicle.template = 'OffroadHatchback'

        lines = self.check_lines()
        texts = [text for _level, text in lines]
        self.assertIn("Wheels: 4 of 4", texts)
        self.assertIn("Steering wheel: found", texts)
        self.assertIn("Seat driver: found", texts)
        self.assertIn("Lights: found", texts)
        for role in ("Driver", "Co-driver", "Hood"):
            self.assertIn("%s: a separate part, it will open" % role, texts)
        print("Found:", scene.dzob_vehicle.found)
        self.assertEqual(scene.dzob_vehicle.found, "4 wheels, steering wheel yes, 2 seats, lights yes, 3 opening parts")
        self.assertIsNotNone(bpy.data.collections.get("DZOB Check"))

        self.assertIn('FINISHED', bpy.ops.dzob.vehicle_create())
        print("Create:", project.last_message)
        self.assertIn("4 wheels, steering wheel yes, 2 seats, lights yes", project.last_message)
        folder = os.path.join(self.root, self.mod, "test_car")
        path = os.path.join(folder, "test_car.p3d")
        for name in ("test_car.p3d", "test_car_wheel.p3d", "config.cpp", "model.cfg", os.path.join("scripts", "4_World", "test_car.c")):
            self.assertTrue(os.path.isfile(os.path.join(folder, name)), name)
        self.assertEqual(scene.get("dzob_last_p3d_VEHICLE"), path)
        self.assertIsNone(bpy.data.collections.get("DZOB Check"), "the check preview is removed by Create")

        # P3D
        special, visual = self.read_model(path)
        self.assertGreaterEqual(len(visual), 1)
        for wanted in ('GEOMETRY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY', 'MEMORY'):
            self.assertIn(wanted, special)
        self.assertGreater(sum(special['GEOMETRY'].mass), 100.0)
        memory = self.selections(special['MEMORY'])
        print("Memory:", sorted(memory))
        for wanted in ("wheel_1_1_axis", "wheel_2_2_axis", "pos_driver", "drivewheel_axis", "light_left", "light_right", "seat_driver"):
            self.assertTrue(any(name.startswith(wanted) for name in memory), wanted)
        visual_sel = self.selections(visual[0])
        for wanted in ("drivewheel", "camo", "light_left", "light_right"):
            self.assertIn(wanted, visual_sel)
        self.assertTrue(any(name.startswith("proxy:") and "crew" in name for name in visual_sel), visual_sel)
        self.assertTrue(any(name.startswith("proxy:") and "test_car_wheel" in name for name in visual_sel), visual_sel)
        # the car stands on the ground: wheels touch y = 0
        wheel_special, wheel_visual = self.read_model(os.path.join(folder, "test_car_wheel.p3d"))
        self.assertIn('GEOMETRY', wheel_special)
        ys = [p[1] for p in wheel_visual[0].points]
        self.assertAlmostEqual(max(ys) - min(ys), 0.68, delta=0.03)

        # the doors and the hood: own models on proxies, animated in model.cfg, own classes in config.cpp
        for role in ("driver", "codriver", "hood"):
            door = os.path.join(folder, "test_car_%s.p3d" % role)
            self.assertTrue(os.path.isfile(door), door)
            door_special, _door_visual = self.read_model(door)
            self.assertIn('GEOMETRY', door_special)
            self.assertTrue(any(name.startswith("proxy:") and ("test_car_%s" % role) in name for name in visual_sel), role)

        # config.cpp, model.cfg, script
        cfg = self.parse(os.path.join(folder, "config.cpp"))
        self.assertIsNotNone(cfg.get_class("root/CfgPatches/test_car"))
        self.assertIsNotNone(cfg.get_class("root/CfgVehicles/test_car"))
        self.assertIsNotNone(cfg.get_class("root/CfgVehicles/test_car/SimulationModule"))
        with open(os.path.join(folder, "config.cpp"), encoding="utf-8") as file:
            text = file.read()
        self.assertRegex(text, r"class test_car\s*:\s*OffroadHatchback")
        self.assertIn('model = "\\%s\\test_car\\test_car.p3d";' % self.mod, text)
        self.assertIn('displayName = "Test \'Car\'";', text)
        self.assertIn('descriptionShort = "A test car";', text)
        mcfg = self.parse(os.path.join(folder, "model.cfg"))
        self.assertIsNotNone(mcfg.get_class("root/CfgModels/test_car"))
        self.assertIsNotNone(mcfg.get_class("root/CfgSkeletons/test_car_skeleton"))
        self.assertIsNotNone(mcfg.get_class("root/CfgModels/test_car/Animations/Doors_driver"))
        self.assertIsNotNone(cfg.get_class("root/CfgVehicles/test_car_Door_Driver"))
        self.assertIsNotNone(cfg.get_class("root/CfgVehicles/test_car_Hood"))
        with open(os.path.join(folder, "scripts", "4_World", "test_car.c"), encoding="utf-8") as file:
            script = file.read()
        self.assertRegex(script, r"class test_car extends CarScript")
        self.assertIn("VehicleAnimInstances.HATCHBACK", script)

        # the add-on's own importer reads both models back
        self.assertGreaterEqual(len(self.reimport(path)), 5)
        self.assertGreaterEqual(len(self.reimport(os.path.join(folder, "test_car_wheel.p3d"))), 4)

    def test_create_motorbike_and_rider(self):
        self.need("motorbikes")
        from DZObjectBuilder.fit import moto_templates
        template = moto_templates.load_library()['Motorbike_02_ColorBase']

        scene = bpy.context.scene
        project = scene.dzob_project
        project.source = motorbike(template)
        project.model_name = "test_moto"
        scene.dzob_vehicle.template = 'Motorbike_02_ColorBase'

        lines = self.check_lines()
        texts = [text for _level, text in lines]
        self.assertIn("Wheels: 2 of 2", texts)
        self.assertIn("Headlight: found", texts)
        print("Found:", scene.dzob_vehicle.found)
        self.assertTrue(scene.dzob_vehicle.found.startswith("2 wheels, rider scale"), scene.dzob_vehicle.found)

        self.assertIn('FINISHED', bpy.ops.dzob.vehicle_create())
        print("Create:", project.last_message)
        folder = os.path.join(self.root, self.mod, "test_moto")
        path = os.path.join(folder, "test_moto.p3d")
        for name in ("test_moto.p3d", "test_moto_wheel_1.p3d", "test_moto_wheel_2.p3d", "config.cpp", "model.cfg",
                     os.path.join("scripts", "4_World", "test_moto.c")):
            self.assertTrue(os.path.isfile(os.path.join(folder, name)), name)
        self.assertEqual(scene.get("dzob_last_p3d_VEHICLE"), path)
        scale = float(re.search(r"scale ([0-9.]+)", project.last_message).group(1))
        self.assertAlmostEqual(scale, 1.0, delta=0.08)

        special, visual = self.read_model(path)
        for wanted in ('GEOMETRY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY', 'MEMORY'):
            self.assertIn(wanted, special)
        memory = self.selections(special['MEMORY'])
        print("Memory:", sorted(memory))
        for wanted in ("axis_drivewheel", "damper_1_axis", "damper_2_axis", "wheel_1_axis", "wheel_2_axis", "seat_driver", "light_1_1"):
            self.assertIn(wanted, memory)
        visual_sel = self.selections(visual[0])
        for wanted in ("drivewheel", "damper_1", "damper_2", "lights_front", "camo"):
            self.assertIn(wanted, visual_sel)
        self.assertTrue(any(name.startswith("proxy:") and "crew" in name for name in visual_sel), visual_sel)

        cfg = self.parse(os.path.join(folder, "config.cpp"))
        self.assertIsNotNone(cfg.get_class("root/CfgVehicles/test_moto"))
        self.assertIsNotNone(cfg.get_class("root/CfgVehicles/test_moto_Wheel_1"))
        with open(os.path.join(folder, "config.cpp"), encoding="utf-8") as file:
            text = file.read()
        self.assertRegex(text, r"class test_moto\s*:\s*Motorbike_02_ColorBase")
        self.assertIn('displayName = "test_moto - front wheel";', text)
        mcfg = self.parse(os.path.join(folder, "model.cfg"))
        self.assertIsNotNone(mcfg.get_class("root/CfgModels/test_moto/Animations/damper_2"))
        with open(os.path.join(folder, "scripts", "4_World", "test_moto.c"), encoding="utf-8") as file:
            self.assertRegex(file.read(), r"class test_moto extends Motorbike_02_ColorBase")

        # Show Rider: the vanilla rider on the bike, the hands on the grips, the pelvis above the seat
        self.assertIn('FINISHED', bpy.ops.dzob.vehicle_rider())
        from DZObjectBuilder.fit import moto_fit
        collection = moto_fit.moto_collection()
        arm = next(obj for obj in bpy.data.objects if obj.type == 'ARMATURE' and len(obj.data.bones) > 100)
        lod1 = next(obj for obj in collection.objects if obj.name.startswith("test_moto_LOD1"))
        import numpy as np
        verts = np.array([tuple(lod1.matrix_world @ v.co) for v in lod1.data.vertices])
        bar_y = verts[:, 2].max()  # the handlebar is the top of the bike
        pelvis = np.array(tuple(arm.matrix_world @ arm.pose.bones["Pelvis"].head))
        print("Pelvis at", np.round(pelvis, 3))
        # sitting on the seat (the pelvis joint a little above it), facing the front (-y in Blender)
        self.assertGreater(pelvis[2], template['seat'][1] * scale)
        self.assertLess(pelvis[2], template['seat'][1] * scale + 0.35)
        for side in ("LeftHand", "RightHand"):
            bone = arm.pose.bones.get(side)
            self.assertIsNotNone(bone, side)
            hand = np.array(tuple(arm.matrix_world @ bone.head))
            near = float(np.min(np.linalg.norm(verts - hand, axis=1)))
            print("%s at %s, %.3f m from the motorbike, handlebar top %.3f" % (side, np.round(hand, 3), near, bar_y))
            self.assertLess(near, 0.15, side)
            self.assertAlmostEqual(hand[2], bar_y, delta=0.1)
            self.assertLess(hand[1], pelvis[1] - 0.2, "%s in front of the pelvis" % side)
        self.assertEqual(bpy.context.scene.frame_current, 10)

        self.assertGreaterEqual(len(self.reimport(path)), 5)

    def test_panel_draw(self):
        """The kind's panel parts draw without errors (a recording stand-in for the Blender layout)."""

        class Layout:
            def __init__(self, log):
                self.log = log
                self.scale_y = 1.0
                self.enabled = True

            def __getattr__(self, name):
                def call(*args, **kwargs):
                    self.log.append((name, args, kwargs))
                    if name in ('operator',):
                        return type("Props", (), {})()
                    return Layout(self.log)
                return call

        from DZObjectBuilder.ui import kind_vehicle
        scene = bpy.context.scene
        for template in ([] if not self.vanilla else ['OffroadHatchback', 'Motorbike_01_ColorBase']):
            scene.dzob_vehicle.template = template
            scene.dzob_vehicle.found = "4 wheels, steering wheel yes"
            log = []
            kind_vehicle.draw_setup(Layout(log), bpy.context)
            kind_vehicle.draw_after_create(Layout(log), bpy.context)
            texts = [kwargs.get('text', '') for _name, _args, kwargs in log]
            self.assertIn("The wheels must be separate mesh pieces", " ".join(texts))
            self.assertIn("steering wheel yes", texts)
            operators = [args[0] for name, args, _kwargs in log if name == 'operator']
            if template.startswith("Motorbike"):
                self.assertIn("dzob.vehicle_rider", operators)
            else:
                self.assertNotIn("dzob.vehicle_rider", operators)
        # without the library: the build buttons
        old = kind_vehicle._libraries
        kind_vehicle._libraries = lambda: ({}, {})
        try:
            log = []
            kind_vehicle.draw_setup(Layout(log), bpy.context)
            operators = [args[0] for name, args, _kwargs in log if name == 'operator']
            self.assertEqual(operators.count("dzob.library_build"), 2)
        finally:
            kind_vehicle._libraries = old

    def test_no_template(self):
        scene = bpy.context.scene
        scene.dzob_project.source = car("no_template")
        from DZObjectBuilder.ui import kind_vehicle
        old = kind_vehicle._libraries
        kind_vehicle._libraries = lambda: ({}, {})
        try:
            with self.assertRaises(RuntimeError) as caught:
                bpy.ops.dzob.vehicle_create()
            self.assertIn("templates are not built", str(caught.exception))
        finally:
            kind_vehicle._libraries = old


if __name__ == "__main__":
    argv = [sys.argv[0]] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    result = unittest.main(argv=argv, exit=False).result
    sys.exit(0 if result.wasSuccessful() else 1)
