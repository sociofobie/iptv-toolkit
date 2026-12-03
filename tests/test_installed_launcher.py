import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from device import DeviceError, KION, PROJECTIVY
from test_device import AndroidStub, BOX, LAUNCHER, PLAYER


class InstalledLauncherTests(unittest.TestCase):
    def setUp(self):
        wait = patch("device.time.sleep")
        wait.start()
        self.addCleanup(wait.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        assets = root / "assets"
        assets.mkdir()
        catalog = {}
        for key, package in (("launchers", LAUNCHER), ("apps", PLAYER)):
            file = assets / (package + ".apk")
            file.write_bytes(package.encode())
            catalog[key] = [dict(name=package, package=package, versionCode=3, file=file.name,
                                 sha256=hashlib.sha256(file.read_bytes()).hexdigest())]
        (assets / "catalog.json").write_text(json.dumps(catalog))
        self.box = AndroidStub(root)
        self.box.versions[PROJECTIVY] = 4
        self.plan = dict(device=BOX, model="DV9135", serial=self.box.serial, launcher=PROJECTIVY, apps=[PLAYER],
                         previousLauncher=KION, previousRemovable=False, cleanup=False, voice=False,
                         phone=False, animations=False)

    def test_available_projectivy_reuses_installed_package_and_installs_selected_apps(self):
        preview = self.box.launcher_state(BOX, self.box.serial)
        self.assertIn(PROJECTIVY, preview["installed"])
        self.assertEqual(preview["current"], KION)
        result = self.box.apply(self.plan, lambda _: None)
        self.assertEqual(result["launcher"], "Projectivy Launcher")
        self.assertEqual(self.box.installations, [PLAYER])
        self.assertEqual((self.box.role, self.box.focus), (PROJECTIVY, PROJECTIVY))
        self.assertEqual(self.box.removals, [])

    def test_stale_selection_cannot_activate_a_disabled_or_missing_package(self):
        self.box.disabled.add(PROJECTIVY)
        for missing in (False, True):
            with self.subTest(missing=missing):
                if missing:
                    self.box.versions.pop(PROJECTIVY)
                    self.box.disabled.clear()
                self.assertNotIn(PROJECTIVY, self.box.launcher_state(BOX, self.box.serial)["installed"])
                with self.assertRaisesRegex(DeviceError, "Projectivy Launcher недоступен"):
                    self.box.apply(self.plan, lambda _: None)
                self.assertEqual((self.box.role, self.box.focus), (KION, KION))
                self.assertFalse(self.box.installations or self.box.removals)

    def test_an_unrelated_accessibility_launcher_is_retained_and_previous_home_restored(self):
        self.plan["launcher"] = LAUNCHER
        original_run = self.box._run

        def intercept(*args, **kwargs):
            if args[-1] == "enabled_accessibility_services":
                return PROJECTIVY + "/.services.ProjectivyAccessibilityService"
            out = original_run(*args, **kwargs)
            if args[-1] == "KEYCODE_HOME":
                self.box.focus = PROJECTIVY
            return out

        self.box._run = intercept
        with self.assertRaisesRegex(DeviceError, "отключите службу Projectivy"):
            self.box.apply(self.plan, lambda _: None)
        self.assertEqual(self.box.role, KION)
        self.assertEqual(self.box.focus, PROJECTIVY)
        self.assertEqual(self.box.disabled, set())
        self.assertFalse(self.box.removals)
        self.assertIn(PROJECTIVY, self.box.versions)

    def test_package_without_an_enabled_home_is_unavailable(self):
        run = self.box._run

        def resolver(*args, **kwargs):
            if "resolve-activity" in args and args[-1] == PROJECTIVY:
                return "No activity found"
            return run(*args, **kwargs)

        self.box._run = resolver
        self.assertNotIn(PROJECTIVY, self.box.launcher_state(BOX, self.box.serial)["installed"])
        with self.assertRaisesRegex(DeviceError, "не объявляет доступный домашний экран"):
            self.box.apply(self.plan, lambda _: None)
        self.assertFalse(self.box.disabled or self.box.installations or self.box.removals)

    def kinopoisk(self, installed_name, bundled_name="2.277.2"):
        package = "ru.kinopoisk.tv"
        manifest = self.box.assets / "catalog.json"
        catalog = json.loads(manifest.read_text())
        app = catalog["apps"][0]
        app.update(name="Кинопоиск", package=package, version=bundled_name, versionCode=1218704,
                   file=package + ".apk")
        (self.box.assets / app["file"]).write_bytes(PLAYER.encode())
        manifest.write_text(json.dumps(catalog))
        self.plan["apps"] = [package]
        self.box.versions[package] = 204334
        self.box.disabled.add(package)
        run = self.box._run

        def versions(*args, **kwargs):
            if args[-3:] == ("dumpsys", "package", package):
                return ("Packages:\n"
                        "  Package [other.app] (abcd):\n    versionName=8.0\n"
                        f"  Package [{package}] (cde):\n    versionName={installed_name}\n"
                        f"Hidden system packages:\n  Package [{package}] (abc):\n    versionName=9.0")
            output = run(*args, **kwargs)
            if "install" in args and Path(args[-1]).stem == package:
                self.box.versions[package] = app["versionCode"]
            return output

        self.box._run = versions
        return package

    def test_newer_kinopoisk_release_with_lower_versioncode_is_kept_and_enabled(self):
        package = self.kinopoisk("2.277.3")
        messages = []
        self.box.apply(self.plan, messages.append)
        self.assertIn("2.277.3", " ".join(messages))
        self.assertEqual(self.box.versions[package], 204334)
        self.assertNotIn(package, self.box.disabled)
        self.assertFalse(self.box.installations)

    def test_numeric_version_order_and_regular_update_rerun(self):
        package = self.kinopoisk("2.0277.02.0")
        self.box.apply(self.plan, lambda _: None)
        self.assertEqual(self.box.installations, [package])
        self.assertNotIn(package, self.box.disabled)
        self.plan.update(previousLauncher=PROJECTIVY, previousRemovable=True)
        self.box.apply(self.plan, lambda _: None)
        self.assertEqual(self.box.installations, [package])

    def test_larger_hidden_system_version_does_not_override_active_release(self):
        package = self.kinopoisk("2.9.9")
        self.box.apply(self.plan, lambda _: None)
        self.assertEqual(self.box.installations, [package])

    def test_alphanumeric_release_uses_versioncode(self):
        package = self.kinopoisk("3.0-beta")
        self.box.apply(self.plan, lambda _: None)
        self.assertEqual(self.box.installations, [package])
