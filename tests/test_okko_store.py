import hashlib
import json
import shlex
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from device import DeviceError, KION, OKKO, PROJECTIVY, RUSTORE
from test_device import AndroidStub, BOX


class StoreBox(AndroidStub):
    def __init__(self, root):
        super().__init__(root)
        self.versions[PROJECTIVY] = 3
        self.route = True
        self.leanback = True
        self.opened = 0

    def _run(self, *args, **kwargs):
        if "-d" in args and any("market://" in arg for arg in args):
            assert args[-2:] == ("-p", RUSTORE)
            assert shlex.split(args[args.index("-d") + 1]) == ["market://details?id=tv.okko.androidtv"]
            if "resolve-activity" in args:
                return RUSTORE + "/.MainActivity" if self.route else "No activity found"
            if "start" in args:
                self.opened += 1
                return "Status: ok"
        if "android.intent.category.LEANBACK_LAUNCHER" in args:
            assert args[-2:] == ("-p", OKKO)
            return OKKO + "/.TV" if self.leanback else "No activity found"
        return super()._run(*args, **kwargs)


class OkkoStoreTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        assets = root / "assets"
        assets.mkdir()
        apk = assets / (RUSTORE + ".apk")
        apk.write_bytes(b"test store")
        (assets / "catalog.json").write_text(json.dumps({"launchers": [], "apps": [
            {"package": RUSTORE, "name": "RuStore TV", "file": apk.name, "versionCode": 3,
             "sha256": hashlib.sha256(apk.read_bytes()).hexdigest()},
            {"package": OKKO, "name": "Okko", "source": "store"}]}))
        self.box = StoreBox(root)
        self.plan = dict(device=BOX, serial=self.box.serial, launcher=PROJECTIVY, apps=[OKKO],
                         cleanup=False, voice=False, phone=False, animations=False)
        self.time = 0
        self.updates = []
        self.confirm = False
        for key, func in (("monotonic", lambda: self.time), ("sleep", self.advance)):
            mock_time = patch("device.time." + key, new=func)
            mock_time.start()
            self.addCleanup(mock_time.stop)

    def advance(self, seconds):
        self.time += seconds
        if self.confirm and self.updates and self.updates[-1]:
            self.box.versions[OKKO] = 1

    def apply(self):
        return self.box.apply(self.plan, lambda _: None, self.updates.append)

    def test_installs_dependency_waits_for_tv_and_skips_duplicate_selection(self):
        self.plan["apps"].append(RUSTORE)
        self.confirm = True
        self.assertEqual(self.apply()["apps"], 2)
        self.assertEqual(self.box.installations, [RUSTORE])
        self.assertEqual(self.box.opened, 1)
        self.assertIn("Установить", self.updates[0])
        self.assertEqual(self.updates[1:], [None])
        self.assertEqual(self.box.focus, PROJECTIVY)

    def test_installs_store_for_okko_alone(self):
        self.confirm = True
        self.assertEqual(self.apply()["apps"], 1)
        self.assertEqual(self.box.installations, [RUSTORE])
        self.assertEqual(self.box.opened, 1)

    def test_reuses_installed_disabled_okko_without_store(self):
        self.box.versions[OKKO] = 2
        self.box.disabled.add(OKKO)
        self.assertEqual(self.apply()["apps"], 1)
        self.assertEqual(self.apply()["apps"], 1)
        self.assertNotIn(OKKO, self.box.disabled)
        self.assertFalse(self.box.installations or self.updates or self.box.opened)

    def test_unknown_store_handler_prevents_launch(self):
        self.box.versions[RUSTORE] = 2
        self.box.route = False
        with self.assertRaisesRegex(DeviceError, "RuStore TV недоступен"):
            self.apply()
        self.assertFalse(self.box.installations or self.updates or self.box.opened)

    def test_absent_tv_entry_point_keeps_waiting_and_times_out(self):
        self.box.versions[RUSTORE] = 2
        self.box.disabled.add(RUSTORE)
        self.confirm = True
        self.box.leanback = False
        with self.assertRaisesRegex(DeviceError, "За пять минут"):
            self.apply()
        self.assertEqual(self.box.opened, 1)
        self.assertEqual(self.updates[-1], None)
        self.assertNotIn(RUSTORE, self.box.disabled)
        self.assertEqual(self.box.role, KION)
