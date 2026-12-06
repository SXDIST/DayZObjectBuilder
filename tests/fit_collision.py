"""
Test of the "Collision & Special LODs" panel (DayZ tab, LODs & Collision) on procedurally built models:

    blender -b -noaudio --factory-startup --python tests/fit_collision.py

Object mode: Geometry as a box and as the model shape (components per part, mass, named properties),
View and Fire Geometry (penetration material presets and a custom rvmat), Memory, LandContact, the
visual LODs 0-5 that are never made twice, Set Mass and Check Closed with its colored preview.
Animal mode: the collision box with 1a-34a and the animal Memory points.
Infected and Weapon modes: without their vanilla library part the operators report it; with a
synthetic template P3D registered as that part (in a temporary library folder) the template LODs
are fitted onto the model. Every result is exported to a P3D and read back.
"""


import os
import sys
import shutil
import tempfile
import unittest

import bpy
import addon_utils


REPO_ROOT = os.getcwd()


def enable_addon():
    sys.path.insert(0, REPO_ROOT)
    addon_utils.enable("DZObjectBuilder", default_set=True, persistent=False)
    return bpy.context.preferences.addons["DZObjectBuilder"].preferences


def make_model():
    """A table: a top and four legs, five separate parts in one object, moved off the origin."""

    import bmesh
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=_scale_matrix((0, 0, 0.75), (1.2, 0.8, 0.05)))
    for x in (-0.55, 0.55):
        for y in (-0.35, 0.35):
            bmesh.ops.create_cube(bm, size=1.0, matrix=_scale_matrix((x, y, 0.36), (0.05, 0.05, 0.72)))
    mesh = bpy.data.meshes.new("Table")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new("Table", mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = (2.0, 1.0, 0.0)
    bpy.context.view_layer.update()
    return obj


def _scale_matrix(location, scale):
    from mathutils import Matrix
    return Matrix.Translation(location) @ Matrix.Diagonal((*scale, 1.0))


def select(obj):
    for other in bpy.context.selected_objects:
        other.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def lod(lod_type):
    from DZObjectBuilder.fit import dayz_lod
    return dayz_lod.find_existing_lod(bpy.context.scene, lod_type_name=lod_type)


def world_bounds(obj):
    points = [obj.matrix_world @ v.co for v in obj.data.vertices]
    return ([min(p[i] for p in points) for i in range(3)], [max(p[i] for p in points) for i in range(3)])


class CollisionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        cls.prefs = enable_addon()
        cls.temp = tempfile.mkdtemp(prefix="dzob_collision_test_")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.temp, ignore_errors=True)

    def setUp(self):
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        for collection in list(bpy.data.collections):
            bpy.data.collections.remove(collection)
        settings = bpy.context.scene.dzob_collision
        for name in ("mode", "geometry_shape", "view_shape", "fire_shape", "fire_material_preset", "total_mass",
                     "add_mass_special", "check_closed", "penetration_rvmat", "visual_levels", "hull_quality",
                     "make_visual", "make_geometry", "make_view", "make_fire", "make_memory", "make_landcontact", "make_view_pilot"):
            settings.property_unset(name)
        settings.fire_custom_material = None
        self.model = make_model()
        select(self.model)

    def export(self, name):
        from DZObjectBuilder.fit import host, p3d as P
        path = os.path.join(self.temp, name + ".p3d")
        host.export_p3d_objects(bpy.context.scene, list(bpy.context.scene.objects), path)
        return {P.lod_type(item.resolution): item for item in P.read_p3d(path).lods}

    def test_object_mode(self):
        from DZObjectBuilder.fit import host, collision
        settings = bpy.context.scene.dzob_collision
        settings.total_mass = 12.5

        # Geometry: a box around the whole table, mass and the default properties
        self.assertIn('FINISHED', bpy.ops.dzob.collision_geometry())
        geometry = lod('GEOMETRY')
        self.assertIsNotNone(geometry)
        self.assertEqual(len(geometry.data.vertices), 8)
        self.assertIsNotNone(geometry.vertex_groups.get("Component01"))
        self.assertAlmostEqual(collision.total_mass_of(geometry), 12.5, places=4)
        low, high = world_bounds(geometry)
        mlow, mhigh = world_bounds(self.model)
        for axis in range(3):
            self.assertAlmostEqual(low[axis], mlow[axis], places=4)
            self.assertAlmostEqual(high[axis], mhigh[axis], places=4)
        props = {key: value for key, value in host.lod_properties(geometry)}
        self.assertEqual(props, {"autocenter": "0", "lodnoshadow": "1"})

        # A second press keeps it
        select(self.model)
        self.assertIn('FINISHED', bpy.ops.dzob.collision_geometry())
        self.assertEqual(len([obj for obj in bpy.context.scene.objects if host.lod_type_of(obj) == 'GEOMETRY']), 1)

        # Model shape: one component per part of the table
        collision.remove_existing(geometry)
        settings.geometry_shape = 'MODEL'
        select(self.model)
        self.assertIn('FINISHED', bpy.ops.dzob.collision_geometry())
        geometry = lod('GEOMETRY')
        self.assertEqual(collision.component_count(geometry), 5)

        # View Geometry by model, Fire Geometry as a box of metal
        select(self.model)
        self.assertIn('FINISHED', bpy.ops.dzob.collision_special(target='VIEW_GEOMETRY'))
        view = lod('VIEW_GEOMETRY')
        self.assertEqual(collision.component_count(view), 5)
        self.assertTrue(view['dayz_mesh_closed'])
        self.assertEqual(len(view.data.materials), 0)
        settings.fire_shape = 'BOX'
        settings.fire_material_preset = 'METAL'
        select(self.model)
        self.assertIn('FINISHED', bpy.ops.dzob.collision_special(target='FIRE_GEOMETRY'))
        fire = lod('FIRE_GEOMETRY')
        self.assertEqual(host.material_paths(fire.data.materials[0])[1], "dz\\data\\data\\penetration\\metalplate.rvmat")

        # A custom rvmat replaces it
        settings.fire_material_preset = 'CUSTOM'
        settings.penetration_rvmat = "dz\\data\\data\\penetration\\wood.rvmat"
        select(self.model)
        self.assertIn('FINISHED', bpy.ops.dzob.collision_special(target='FIRE_GEOMETRY'))
        self.assertEqual(len([obj for obj in bpy.context.scene.objects if host.lod_type_of(obj) == 'FIRE_GEOMETRY']), 1)
        fire = lod('FIRE_GEOMETRY')
        self.assertEqual(host.material_paths(fire.data.materials[0])[1], "dz\\data\\data\\penetration\\wood.rvmat")

        # Memory and LandContact
        select(self.model)
        self.assertIn('FINISHED', bpy.ops.dzob.collision_memory())
        memory = lod('MEMORY')
        names = {group.name for group in memory.vertex_groups}
        self.assertTrue({"invview", "boundingbox_min", "boundingbox_max", "ce_center", "ce_radius", "throwingimpulseposition"} <= names, names)
        select(self.model)
        self.assertIn('FINISHED', bpy.ops.dzob.collision_landcontact())
        land = lod('LANDCONTACT')
        self.assertEqual(len(land.data.vertices), 4)
        self.assertTrue(all(abs((land.matrix_world @ v.co).z - mlow[2]) < 1e-5 for v in land.data.vertices))

        # Visual LODs 0, 1 and 3; a second press makes nothing new
        settings.visual_levels = (True, True, False, True, False, False)
        select(self.model)
        self.assertIn('FINISHED', bpy.ops.dzob.collision_visual_lods())
        visuals = sorted(obj['dayz_lod_level'] for obj in bpy.context.scene.objects if obj.get('dayz_generated_visual_lod'))
        self.assertEqual(visuals, [0, 1, 3])
        select(self.model)
        self.assertIn('FINISHED', bpy.ops.dzob.collision_visual_lods())
        self.assertEqual(len([obj for obj in bpy.context.scene.objects if obj.get('dayz_generated_visual_lod')]), 3)

        # Set Mass on everything, Check Closed with an open View Geometry
        settings.total_mass = 3.0
        self.assertIn('FINISHED', bpy.ops.dzob.collision_apply_mass())
        for obj in (lod('GEOMETRY'), lod('VIEW_GEOMETRY'), lod('FIRE_GEOMETRY')):
            self.assertAlmostEqual(collision.total_mass_of(obj), 3.0, places=4)
        import bmesh
        bm = bmesh.new()
        bm.from_mesh(view.data)
        bm.faces.ensure_lookup_table()
        bmesh.ops.delete(bm, geom=[bm.faces[0]], context='FACES_ONLY')
        bm.to_mesh(view.data)
        bm.free()
        self.assertIn('FINISHED', bpy.ops.dzob.collision_check_closed())
        self.assertFalse(view['dayz_mesh_closed'])
        preview = bpy.data.collections.get("DZOB Check")
        self.assertIsNotNone(preview)
        self.assertEqual(len(preview.objects), 1)
        self.assertIn('FINISHED', bpy.ops.dzob.collision_clear_check())
        self.assertIsNone(bpy.data.collections.get("DZOB Check"))

        # Everything exports and reads back
        lods = self.export("object_mode")
        for wanted in ('RESOLUTION', 'GEOMETRY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY', 'MEMORY', 'LANDCONTACT'):
            self.assertIn(wanted, lods)
        self.assertAlmostEqual(sum(lods['GEOMETRY'].mass), 3.0, places=3)
        self.assertEqual({face.material for face in lods['FIRE_GEOMETRY'].faces}, {"dz\\data\\data\\penetration\\wood.rvmat"})
        self.assertIn("throwingimpulseposition", {s.name for s in lods['MEMORY'].selections})

    def test_make_ticked(self):
        """The merged panel's one button: every ticked LOD in one go, hull shapes, the user's named
        properties, and nothing made twice on a second press."""

        from DZObjectBuilder.fit import host, collision
        scene = bpy.context.scene
        settings = scene.dzob_collision
        settings.total_mass = 20.0
        settings.geometry_shape = 'HULL'
        settings.fire_shape = 'HULL'
        settings.view_shape = 'BOX'
        settings.hull_quality = 10
        settings.make_landcontact = True
        settings.make_view_pilot = True
        item = scene.dzob_fire_geometry_lod.named_properties.add()
        item.name = "dzobtest"
        item.value = "7"

        self.assertIn('FINISHED', bpy.ops.dzob.lods_make(only='ALL'))
        for lod_type in ('GEOMETRY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY', 'MEMORY', 'LANDCONTACT', 'VIEW'):
            self.assertIsNotNone(lod(lod_type), lod_type)

        # the hull wraps the whole table: one convex component, the legs' gaps closed over
        geometry = lod('GEOMETRY')
        self.assertIsNotNone(geometry.vertex_groups.get("Component01"))
        self.assertIsNone(geometry.vertex_groups.get("Component02"))
        self.assertLessEqual(len(geometry.data.vertices), 40)
        self.assertAlmostEqual(collision.total_mass_of(geometry), 20.0, places=3)
        low, high = world_bounds(geometry)
        mlow, mhigh = world_bounds(self.model)
        for axis in range(3):
            self.assertAlmostEqual(low[axis], mlow[axis], places=3)
            self.assertAlmostEqual(high[axis], mhigh[axis], places=3)
        self.assertTrue(collision.mesh_closed_info(lod('FIRE_GEOMETRY'))[0])
        self.assertIn(("dzobtest", "7"), list(host.lod_properties(lod('FIRE_GEOMETRY'))))

        # visual LODs: the model became LOD 0 and four decimated copies follow it
        resolutions = sorted(host.lod_resolution(obj) for obj in scene.objects if host.is_lod(obj) and host.lod_type_of(obj) == 'RESOLUTION')
        self.assertEqual(len(resolutions), 5)

        # a second press keeps what is there
        count = len(scene.objects)
        bpy.ops.dzob.lods_make(only='ALL')
        self.assertEqual(len([obj for obj in scene.objects if host.lod_type_of(obj) == 'RESOLUTION']), 5)
        self.assertEqual(len(scene.objects), count)

        # one LOD alone, with its own button
        collision.remove_existing(lod('LANDCONTACT'))
        self.assertIn('FINISHED', bpy.ops.dzob.lods_make(only='LANDCONTACT'))
        self.assertIsNotNone(lod('LANDCONTACT'))

        # the whole set exports
        lods = self.export("ticked")
        for lod_type in ('GEOMETRY', 'VIEW_GEOMETRY', 'FIRE_GEOMETRY', 'MEMORY', 'LANDCONTACT'):
            self.assertIn(lod_type, lods)

    def test_animal_mode(self):
        from DZObjectBuilder.fit import host
        settings = bpy.context.scene.dzob_collision
        settings.mode = 'ANIMAL'
        settings.animal_forward_axis = 'X+'

        self.assertIn('FINISHED', bpy.ops.dzob.collision_geometry())
        geometry = lod('GEOMETRY')
        names = {group.name for group in geometry.vertex_groups}
        self.assertIn("Component01", names)
        self.assertTrue({"%da" % index for index in range(1, 35)} <= names)
        self.assertEqual(dict(host.lod_properties(geometry)), {"autocenter": "0"})
        # pressing again replaces the animal Geometry instead of keeping an old one
        select(self.model)
        self.assertIn('FINISHED', bpy.ops.dzob.collision_geometry())
        self.assertEqual(len([obj for obj in bpy.context.scene.objects if host.lod_type_of(obj) == 'GEOMETRY']), 1)

        select(self.model)
        self.assertIn('FINISHED', bpy.ops.dzob.collision_memory())
        memory = lod('MEMORY')
        self.assertEqual({group.name for group in memory.vertex_groups}, {"aimpoint", "camera", "head", "pilot", "spine2"})
        head = memory.matrix_world @ memory.data.vertices[memory.vertex_groups["head"].index].co
        _low, high = world_bounds(self.model)
        self.assertGreater(head.x, self.model.matrix_world.translation.x)  # the head is on +X
        self.assertLess(head.x, high[0] + 1e-6)

        lods = self.export("animal_mode")
        self.assertIn('GEOMETRY', lods)
        self.assertIn('MEMORY', lods)

    def test_templates_missing(self):
        from DZObjectBuilder.fit import library
        library.load_builders()
        settings = bpy.context.scene.dzob_collision
        cache = os.path.join(self.temp, "empty_library")
        os.makedirs(cache, exist_ok=True)
        old = dict(library._OVERRIDE)
        saved = {key: library.BUILDERS.pop(key) for key in ("infected_special_lods", "weapon_special_lods") if key in library.BUILDERS}
        library.set_paths(cache=cache)
        try:
            for mode in ('INFECTED', 'WEAPON'):
                settings.mode = mode
                select(self.model)
                # an operator that reports an error raises in a script
                with self.assertRaises(RuntimeError) as caught:
                    bpy.ops.dzob.collision_geometry()
                self.assertIn("vanilla library", str(caught.exception))
                self.assertIsNone(lod('GEOMETRY'))
        finally:
            library._OVERRIDE.clear()
            library._OVERRIDE.update(old)
            library.BUILDERS.update(saved)

    def test_templates(self):
        """A synthetic template registered as the library part: its LODs are fitted onto the model."""

        from DZObjectBuilder.fit import library, host, p3d as P
        library.load_builders()

        cache = os.path.join(self.temp, "library")
        os.makedirs(cache, exist_ok=True)
        old = dict(library._OVERRIDE)
        saved = {key: library.BUILDERS.get(key) for key in ("infected_special_lods", "weapon_special_lods")}

        def box_lod(resolution, lo, hi, selections=(), props=()):
            x0, y0, z0 = lo
            x1, y1, z1 = hi
            points = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
            quads = [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)]
            faces = [P.Face(list(q), [0, 0, 0, 0], [(0, 0)] * 4) for q in quads]
            item = P.LOD(resolution, points, [0] * 8, [(0.0, 1.0, 0.0)], faces, uv_sets={0: [(0, 0)] * 24})
            item.properties = list(props)
            item.selections = [P.Selection(name, bytes([1] * 8), bytes([1] * 6)) for name in selections]
            return item

        def builder_for(key, filename, selections, memory_names):
            def build(ctx):
                # visual reference 2 x 1 x 2 (P3D axes), special LODs inside it
                model = P.P3D([
                    box_lod(1.0, (-1, 0, -0.5), (1, 2, 0.5)),
                    box_lod(1.0e13, (-0.5, 0, -0.25), (0.5, 2, 0.25), ["Component01"] + list(selections), (("class", "man"),)),
                    box_lod(6.0e15, (-0.5, 0, -0.25), (0.5, 2, 0.25), ["Component01"]),
                    box_lod(7.0e15, (-0.5, 0, -0.25), (0.5, 2, 0.25), ["Component01"]),
                ])
                memory = P.LOD(1.0e15, [(0.0, 1.8, 0.0), (1.0, 1.0, 0.0)], [0, 0], [(0.0, 1.0, 0.0)], [])
                memory.selections = [P.Selection(name, bytes([1 if i == index else 0 for i in range(2)]), b"") for index, name in enumerate(memory_names)]
                model.lods.append(memory)
                P.write_p3d(model, ctx.path(filename))
            library.builder(key, key, "test", [filename], order=99)(build)

        builder_for("infected_special_lods", "test_infected.p3d", ["1a", "1c"], ["head", "aimpoint"])
        builder_for("weapon_special_lods", "test_weapon.p3d", [], ["usti hlavne", "eye"])
        library.set_paths(cache=cache, root=self.temp)
        try:
            os.makedirs(os.path.join(self.temp, "DZ"), exist_ok=True)
            results = library.build(["infected_special_lods", "weapon_special_lods"], force=True)
            self.assertEqual(results, {"infected_special_lods": "", "weapon_special_lods": ""})

            settings = bpy.context.scene.dzob_collision
            settings.mode = 'INFECTED'
            self.assertIn('FINISHED', bpy.ops.dzob.collision_geometry())
            geometry = lod('GEOMETRY')
            self.assertTrue({"1a", "1c", "Component01"} <= {group.name for group in geometry.vertex_groups})
            self.assertEqual(dict(host.lod_properties(geometry)).get("class"), "man")
            # fitted: the reference box spans the model, so the Geometry is the middle half in X
            low, high = world_bounds(geometry)
            mlow, mhigh = world_bounds(self.model)
            width = mhigh[0] - mlow[0]
            self.assertAlmostEqual(low[0], mlow[0] + width * 0.25, places=4)
            self.assertAlmostEqual(high[0], mhigh[0] - width * 0.25, places=4)
            self.assertAlmostEqual(low[2], mlow[2], places=4)
            self.assertAlmostEqual(high[2], mhigh[2], places=4)

            select(self.model)
            self.assertIn('FINISHED', bpy.ops.dzob.collision_special(target='FIRE_GEOMETRY'))
            self.assertTrue(lod('FIRE_GEOMETRY').get('dayz_infected_template'))
            select(self.model)
            self.assertIn('FINISHED', bpy.ops.dzob.collision_memory())
            self.assertEqual({group.name for group in lod('MEMORY').vertex_groups}, {"head", "aimpoint"})
            lods = self.export("infected_mode")
            self.assertTrue({'GEOMETRY', 'FIRE_GEOMETRY', 'MEMORY'} <= set(lods))

            for obj in [obj for obj in bpy.context.scene.objects if obj is not self.model]:
                bpy.data.objects.remove(obj)
            settings.mode = 'WEAPON'
            select(self.model)
            self.assertIn('FINISHED', bpy.ops.dzob.collision_geometry())
            props = dict(host.lod_properties(lod('GEOMETRY')))
            self.assertEqual(props.get("canocclude"), "0")
            self.assertEqual(props.get("class"), "man")  # the template's own properties are kept
            select(self.model)
            self.assertIn('FINISHED', bpy.ops.dzob.collision_memory())
            self.assertIn("usti hlavne", {group.name for group in lod('MEMORY').vertex_groups})
        finally:
            library._OVERRIDE.clear()
            library._OVERRIDE.update(old)
            for key, value in saved.items():
                if value is None:
                    library.BUILDERS.pop(key, None)
                else:
                    library.BUILDERS[key] = value


if __name__ == "__main__":
    argv = [sys.argv[0]] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    result = unittest.main(argv=argv, exit=False).result
    sys.exit(0 if result.wasSuccessful() else 1)
