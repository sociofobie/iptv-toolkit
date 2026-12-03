import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from device import DeviceError, KION, SETUP_TIMEOUT
from test_device import AndroidStub, BOX, OLD


TVOS = "com.techgenius.tvoslauncher"
MAIN = TVOS + "/com.techgenius.tvoslauncher.MainActivity"
SETUP = TVOS + "/.SetupActivity"
PERMISSION = "com.google.android.permissioncontroller/com.android.permissioncontroller.permission.ui.GrantPermissionsActivity"


class FirstRunBox(AndroidStub):
    def __init__(self, root):
        super().__init__(root)
        self.initial = []
        self.after_home = []
        self.screens = []
        self.foreground_user = 0
        self.alias_target = ""
        self.kion_priority = True
        self.keys = 0

    def _run(self, *args, **kwargs):
        if "resolve-activity" in args:
            target = args[-1] if "-p" in args else KION if self.kion_priority and KION not in self.disabled else self.role
            if target == TVOS and TVOS in self.versions:
                if "--brief" not in args:
                    return "ActivityInfo:\n    taskAffinity=tv targetActivity=" + (self.alias_target or "null")
                return TVOS + ("/.HomeAlias" if self.alias_target else "/.MainActivity")
        if args[-3:] == ("dumpsys", "activity", "activities"):
            front = self.focus + "/.Home"
            if self.focus == TVOS:
                front = self.screens.pop(0) if len(self.screens) > 1 else self.screens[0] if self.screens else MAIN
            return f"topResumedActivity=ActivityRecord{{0 u{self.foreground_user} {front} t11}}"
        result = super()._run(*args, **kwargs)
        if "start" in args:
            self.screens = list(self.initial)
        if args[-1] == "KEYCODE_HOME":
            self.keys += 1
            self.screens = list(self.after_home)
        return result


class LauncherSetupTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        assets = root / "assets"
        assets.mkdir()
        payload = assets / (TVOS + ".apk")
        payload.write_bytes(b"tvOS")
        (assets / "catalog.json").write_text(json.dumps({"launchers": [{
            "name": "tvOS Launcher", "package": TVOS, "file": payload.name,
            "versionCode": 3, "sha256": hashlib.sha256(payload.read_bytes()).hexdigest()
        }], "apps": []}))
        self.box = FirstRunBox(root)
        self.plan = dict(device=BOX, model="DV9135", serial=self.box.serial, launcher=TVOS, apps=[],
                         cleanup=True, voice=False, phone=False, animations=False,
                         previousLauncher=KION, previousRemovable=False)
        self.time = 0
        for key, func in (("monotonic", lambda: self.time), ("sleep", self.advance)):
            mock_time = patch("device.time." + key, new=func)
            mock_time.start()
            self.addCleanup(mock_time.stop)

    def advance(self, seconds):
        self.time += seconds

    def test_waits_through_setup_and_permission_before_assigning_home(self):
        self.box.initial = [MAIN, SETUP, PERMISSION, SETUP, MAIN]
        self.box.alias_target = ".MainActivity"
        updates, messages = [], []

        def setup(message):
            updates.append(message)
            self.assertEqual(self.box.role, KION)
            self.assertFalse(self.box.disabled or self.box.removals)
            self.assertEqual(self.box.keys, 0)

        result = self.box.apply(self.plan, messages.append, setup)
        self.assertIn("автоматически", updates[0])
        self.assertEqual(updates[1:], [None])
        self.assertIn(updates[0], messages)
        self.assertEqual(result["launcher"], "tvOS Launcher")
        self.assertEqual(self.box.installations, [TVOS])
        self.assertEqual(self.box.role, TVOS)
        self.assertIn(KION, self.box.disabled)

    def test_onboarding_after_pressing_home_precedes_optional_kion_cleanup(self):
        self.box.kion_priority = False
        self.box.after_home = [PERMISSION, SETUP, MAIN]
        updates = []

        def setup(message):
            updates.append(message)
            if message:
                self.assertEqual(self.box.role, TVOS)
                self.assertNotIn(KION, self.box.disabled)
                self.box.after_home = [MAIN]

        self.box.apply(self.plan, lambda _: None, setup)
        self.assertEqual(len(updates), 2)
        self.assertIsNone(updates[-1])
        self.assertEqual(self.box.installations, [TVOS])

    def test_timeout_after_pressing_home_keeps_previous_launcher(self):
        self.box.versions[OLD] = 2
        self.box.role = OLD
        self.plan.update(previousLauncher=OLD, previousRemovable=True)
        self.box.after_home = [SETUP]
        updates = []
        with self.assertRaisesRegex(DeviceError, "пять минут"):
            self.box.apply(self.plan, lambda _: None, updates.append)
        self.assertEqual(len(updates), 2)
        self.assertIsNone(updates[-1])
        self.assertGreaterEqual(self.time, SETUP_TIMEOUT)
        self.assertIn(OLD, self.box.versions)
        self.assertEqual(self.box.role, OLD)
        self.assertFalse(self.box.disabled or self.box.removals)

    def test_no_callback_still_logs_wait_and_resumes(self):
        self.box.initial = [PERMISSION, SETUP, MAIN]
        messages = []
        self.box.apply(self.plan, messages.append)
        self.assertTrue(any("Завершите настройку" in message for message in messages))
        self.assertEqual(self.box.installations, [TVOS])

    def test_unrelated_home_is_not_a_setup_screen(self):
        self.box.after_home = ["app.some.other/.Home"]
        updates = []
        with self.assertRaisesRegex(DeviceError, "Домой"):
            self.box.apply(self.plan, lambda _: None, updates.append)
        self.assertFalse(updates)
        self.assertLess(self.time, 10)
        self.assertEqual(self.box.role, KION)
        self.assertFalse(self.box.disabled)

    def test_profile_changed_during_initial_setup(self):
        self.box.initial = [SETUP, MAIN]
        updates = []

        def setup(message):
            updates.append(message)
            self.box.foreground_user = 10

        with self.assertRaisesRegex(DeviceError, "профиль"):
            self.box.apply(self.plan, lambda _: None, setup)
        self.assertIsNone(updates[-1])
        self.assertEqual(self.box.role, KION)
        self.assertFalse(self.box.disabled or self.box.removals or self.box.keys)

    def test_user_change_of_home_during_setup_is_preserved(self):
        self.box.versions[OLD] = 2
        self.box.after_home = [SETUP, MAIN]
        updates = []

        def setup(message):
            updates.append(message)
            if message:
                self.box.role = OLD

        with self.assertRaisesRegex(DeviceError, "домашний экран был изменён"):
            self.box.apply(self.plan, lambda _: None, setup)
        self.assertIsNone(updates[-1])
        self.assertEqual(self.box.role, OLD)
        self.assertFalse(self.box.disabled or self.box.removals)
