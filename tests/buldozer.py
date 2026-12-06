"""
View in Buldozer must not leave Object Builder starting Buldozer on every start (fit/buldozer.py).

    blender -b -noaudio --factory-startup --python tests/buldozer.py

Object Builder's "Start viewer during startup time" is switched on for one start from Blender and put
back once Buldozer is up, again when Object Builder exits, and on the next start of the add-on when
Blender was closed in between. The registry, the processes and the note file are faked: nothing of
Wine, DayZ Tools or the game is touched.
"""


import os
import sys
import tempfile
import threading
import unittest

import bpy
import addon_utils


REPO_ROOT = os.getcwd()
sys.path.insert(0, REPO_ROOT)
addon_utils.enable("DZObjectBuilder", default_set=True, persistent=False)

from DZObjectBuilder.fit import buldozer  # noqa: E402


class FakeProcess:
    """A process that is running until finish() is called."""

    def __init__(self):
        self.done = threading.Event()

    def poll(self):
        return 0 if self.done.is_set() else None

    def wait(self):
        self.done.wait(10)
        return 0

    def finish(self):
        self.done.set()


class StartupOptionTest(unittest.TestCase):

    def setUp(self):
        self.registry = {buldozer.STARTUP_VALUE: "", buldozer.VIEWER_VALUE: '"Z:\\DayZ_x64.exe" -buldozer -profiles="P:\\DZOB_Buldozer\\profile"'}
        self.viewers = set()
        self.note = os.path.join(tempfile.mkdtemp(prefix="dzob_buldozer_"), "note.txt")
        self.saved = {name: getattr(buldozer, name) for name in ("_read", "_writer", "_viewer_pids", "_restore_note")}
        buldozer._read = lambda name: self.registry.get(name, "")
        buldozer._writer = lambda: self.registry.update
        buldozer._viewer_pids = lambda: set(self.viewers)
        buldozer._restore_note = lambda: self.note

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(buldozer, name, value)

    def startup(self):
        return self.registry[buldozer.STARTUP_VALUE]

    def run_watch(self, process, restore, note, before, generation):
        thread = threading.Thread(target=buldozer._watch, args=(process, restore, note, before, generation, 30), daemon=True)
        thread.start()
        return thread

    def wait_for(self, check, seconds=15):
        import time
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if check():
                return True
            time.sleep(0.2)
        return check()

    def test_on_for_one_start_only(self):
        restore, note = buldozer._switch_startup_on()
        self.assertEqual(self.startup(), "1")
        self.assertTrue(os.path.isfile(note))

        process = FakeProcess()
        buldozer._STATE["generation"] += 1
        thread = self.run_watch(process, restore, note, set(), buldozer._STATE["generation"])
        self.assertEqual(self.startup(), "1", "put back before Buldozer was up")

        self.viewers.add("101")
        self.assertTrue(self.wait_for(lambda: self.startup() == ""), "not put back once Buldozer was up")

        self.registry[buldozer.STARTUP_VALUE] = "1"  # Object Builder writes back what it read on exit
        process.finish()
        thread.join(20)
        self.assertEqual(self.startup(), "", "not put back after Object Builder exited")
        self.assertFalse(os.path.isfile(note))

    def test_old_buldozer_is_not_taken_for_the_new_one(self):
        self.viewers.add("50")  # a Buldozer from before the start
        restore, note = buldozer._switch_startup_on()
        buldozer._STATE["generation"] += 1
        process = FakeProcess()
        thread = self.run_watch(process, restore, note, {"50"}, buldozer._STATE["generation"])
        self.assertFalse(self.wait_for(lambda: self.startup() == "", seconds=5), "put back before the new Buldozer came up")
        self.viewers.add("51")
        self.assertTrue(self.wait_for(lambda: self.startup() == ""))
        process.finish()
        thread.join(20)

    def test_earlier_watcher_leaves_a_new_start_alone(self):
        restore_a, note_a = buldozer._switch_startup_on()
        buldozer._STATE["generation"] += 1
        first = FakeProcess()
        thread = self.run_watch(first, restore_a, note_a, set(), buldozer._STATE["generation"])

        buldozer._STATE["generation"] += 1  # View in Buldozer pressed again: the first one is closed
        buldozer._switch_startup_on()
        first.finish()
        thread.join(20)
        self.assertEqual(self.startup(), "1", "the first watcher switched the option off under the new start")

    def test_value_the_user_had_is_kept(self):
        self.registry[buldozer.STARTUP_VALUE] = "0"
        restore, _note = buldozer._switch_startup_on()
        restore()
        self.assertEqual(self.startup(), "0")

    def test_add_on_start_restores(self):
        with open(self.note, "w", encoding="utf8") as file:
            file.write("")
        self.registry[buldozer.STARTUP_VALUE] = "1"
        buldozer.restore_startup()
        self.assertTrue(self.wait_for(lambda: self.startup() == ""))
        self.assertTrue(self.wait_for(lambda: not os.path.isfile(self.note)))

    def test_add_on_start_undoes_older_versions(self):
        self.registry[buldozer.STARTUP_VALUE] = "1"
        buldozer.restore_startup()
        self.assertTrue(self.wait_for(lambda: self.startup() == ""), "an older version's setting was left on")

    def test_add_on_start_leaves_a_foreign_viewer(self):
        self.registry[buldozer.STARTUP_VALUE] = "1"
        self.registry[buldozer.VIEWER_VALUE] = '"C:\\Games\\DayZ\\DayZ_x64.exe" -buldozer'
        buldozer.restore_startup()
        self.assertFalse(self.wait_for(lambda: self.startup() == "", seconds=2))


if __name__ == "__main__":
    result = unittest.main(argv=[sys.argv[0]] + (sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []), exit=False).result
    sys.exit(0 if result.wasSuccessful() else 1)
