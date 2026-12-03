import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from device import DeviceError, KION, OKKO, PROJECTIVY
from test_device import AndroidStub, BOX


TORRSERVE = "ru.yourok.torrserve"
SPLITS = ("config.armeabi_v7a", "config.xhdpi")
OKKO_CODE = 2009439


class SplitBox(AndroidStub):
    def __init__(self, root):
        super().__init__(root)
        self.versions[PROJECTIVY] = 3
        self.sessions = []
        self.files = ["base.apk", *(f"split_{name}.apk" for name in SPLITS)]
        self.leanback = OKKO + "/.One\n" + OKKO + "/ru.okko.tv.app.presentation.RootActivity"
        self.reported_code = OKKO_CODE
        self.path_queries = 0

    def _run(self, *args, **kwargs):
        if "install-multiple" in args:
            assert args[:6] == ("-t", "3", "install-multiple", "-r", "--user", "0")
            files = [Path(file) for file in args[6:]]
            assert all(file.is_file() for file in files)
            self.sessions.append([file.name for file in files])
            self.versions[OKKO] = self.reported_code
            return "Success"
        if args[-5:] == ("pm", "path", "--user", "0", OKKO):
            self.path_queries += 1
            return "\n".join("package:/data/app/test/" + name for name in self.files)
        if "android.intent.category.LEANBACK_LAUNCHER" in args:
            assert args[3:] == ("cmd", "package", "query-activities", "--components", "--user", "0",
                                "-a", "android.intent.action.MAIN", "-c", "android.intent.category.LEANBACK_LAUNCHER",
                                "-p", OKKO)
            return self.leanback
        return super()._run(*args, **kwargs)


class SplitInstallTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.assets = root / "assets"
        self.assets.mkdir()

        def part(filename):
            content = filename.encode()
            (self.assets / filename).write_bytes(content)
            return {"file": filename, "sha256": hashlib.sha256(content).hexdigest(), "size": len(content)}

        self.okko = dict(part(OKKO + ".apk"), package=OKKO, name="Okko", versionCode=OKKO_CODE,
                         splits=[dict(part(name + ".apk"), splitName=name) for name in SPLITS])
        torrserve = dict(part(TORRSERVE + ".apk"), package=TORRSERVE, name="TorrServe", versionCode=3)
        (self.assets / "catalog.json").write_text(json.dumps({"launchers": [], "apps": [self.okko, torrserve]}))
        self.box = SplitBox(root)
        self.plan = dict(device=BOX, serial=self.box.serial, launcher=PROJECTIVY, apps=[OKKO, TORRSERVE],
                         cleanup=False, voice=False, phone=False, animations=False)
        pause = patch("device.time.sleep")
        pause.start()
        self.addCleanup(pause.stop)

    def apply(self):
        return self.box.apply(self.plan, lambda _: None)

    def test_installs_split_set_atomically_and_torrserve_normally(self):
        self.assertEqual(self.apply()["apps"], 2)
        self.assertEqual(self.apply()["apps"], 2)
        self.assertEqual(self.box.sessions, [[OKKO + ".apk", *(name + ".apk" for name in SPLITS)]])
        self.assertEqual(self.box.installations, [TORRSERVE])
        self.assertEqual(self.box.path_queries, 1)

    def test_updates_old_okko_using_all_parts(self):
        self.box.versions[OKKO] = 100
        self.apply()
        self.assertEqual(self.box.versions[OKKO], OKKO_CODE)
        self.assertEqual(len(self.box.sessions), 1)
        self.assertEqual(len(self.box.sessions[0]), 3)

    def test_missing_or_changed_split_fails_before_any_device_mutation(self):
        self.plan["apps"].reverse()
        path = self.assets / self.okko["splits"][-1]["file"]
        path.unlink()
        with self.assertRaisesRegex(DeviceError, "Проверьте файл"):
            self.apply()
        path.write_bytes(b"damaged")
        with self.assertRaisesRegex(DeviceError, "Контрольная сумма"):
            self.apply()
        self.assertEqual((self.box.role, self.box.focus), (KION, KION))
        self.assertFalse(self.box.disabled or self.box.sessions or self.box.installations)

    def test_mismatched_device_version_is_not_reported_as_success(self):
        self.box.reported_code = OKKO_CODE - 1
        with self.assertRaisesRegex(DeviceError, "подтвердить установку Okko"):
            self.apply()
        self.assertFalse(self.box.installations)

    def test_missing_installed_split_is_reported_by_name(self):
        self.box.files.remove("split_config.xhdpi.apk")
        with self.assertRaisesRegex(DeviceError, r"split_config\.xhdpi\.apk"):
            self.apply()
        self.assertFalse(self.box.installations)

    def test_existing_monolithic_okko_is_preserved_and_enabled(self):
        self.plan["apps"] = [OKKO]
        self.box.files = ["base.apk"]
        for code in (OKKO_CODE, OKKO_CODE + 1):
            with self.subTest(version=code):
                self.box.versions[OKKO] = code
                self.box.disabled.add(OKKO)
                self.apply()
                self.assertNotIn(OKKO, self.box.disabled)
                self.assertEqual(self.box.versions[OKKO], code)
        self.assertFalse(self.box.sessions or self.box.installations or self.box.path_queries)

    def test_foreign_tv_activity_does_not_confirm_existing_okko(self):
        self.box.versions[OKKO] = OKKO_CODE
        self.box.leanback = "android/com.android.internal.app.ResolverActivity"
        with self.assertRaisesRegex(DeviceError, "экран Okko"):
            self.apply()
        self.assertFalse(self.box.sessions or self.box.installations)
