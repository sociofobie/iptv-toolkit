import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from device import CLEANUP, KION, PHONE, VOICE, DeviceError, Toolkit, local_address


BOX = "192.168.1.25:5555"
LAUNCHER = "app.launcher"
PLAYER = "app.player"


class AndroidStub(Toolkit):
    """Models the firmware's higher priority KION HOME while its package is enabled."""
    def __init__(self, root):
        super().__init__(root)
        self.versions = {"android": 30, KION: 2, **dict.fromkeys((*CLEANUP, VOICE, PHONE), 1)}
        self.disabled = set()
        self.role = KION
        self.focus = KION
        self.settings = {}
        self.installations = []
        self.fail_home = False
        self.serial = "test-serial"

    def _run(self, *args, timeout=15):
        if args == ("devices", "-l"):
            return f"List of devices attached\n{BOX} device model:DV9135 transport_id:3\nusb-id unauthorized transport_id:4"
        if args == ("mdns", "services"):
            return (f"adb-this _adb._tcp {BOX}\nadb-other _adb._tcp 192.168.1.50:5555\n"
                    "untrusted _adb._tcp 8.8.8.8:5555\nadb-pair _adb-tls-pairing._tcp 192.168.1.12:10000")
        if args[:2] != ("-t", "3"):
            raise AssertionError(args)
        args = args[2:]
        if args[0] == "install":
            pkg = Path(args[-1]).stem
            self.versions[pkg] = 3
            self.installations.append(pkg)
            return "Success"
        assert args[0] == "shell", args
        args = args[1:]
        if args[0] == "getprop":
            return {"ro.product.model": "DV9135", "ro.product.device": "DV9135-KRM", "ro.serialno": self.serial}[args[1]]
        if args == ("am", "get-current-user"):
            return "0"
        if args[:3] == ("pm", "list", "packages"):
            packages = self.versions if args[-1] == "0" else [p for p in self.versions if p == args[-1]]
            if "--show-versioncode" in args:
                return "\n".join(f"package:{p} versionCode:{self.versions[p]}" for p in packages)
            return "\n".join(f"package:{p}" for p in packages if (p in self.disabled) == ("-d" in args))
        if args[:3] == ("cmd", "package", "resolve-activity"):
            pkg = args[-1] if "-p" in args else KION if KION not in self.disabled else self.role
            if pkg in self.disabled or pkg not in self.versions:
                return "No activity found"
            return pkg + "/.Home"
        if args[:2] == ("dumpsys", "role"):
            return "user_id=0\nname=android.app.role.HOME\n  holders=" + self.role + "\n}"
        if args[:2] == ("am", "start"):
            self.focus = args[-1].split("/")[0]
            return "Status: ok"
        if args[:3] == ("dumpsys", "activity", "activities"):
            return "mResumedActivity: ActivityRecord{x u0 " + self.focus + "/.Home}"
        if args[:3] == ("cmd", "package", "set-home-activity"):
            self.role = args[-1].split("/")[0]
            return "Success"
        if args[:2] == ("dumpsys", "package"):
            return "User 0: installed=true enabled=0"
        if args[:2] == ("pm", "disable-user"):
            self.disabled.add(args[-1])
            return f"Package {args[-1]} new state: disabled-user"
        if args[:2] in (("pm", "default-state"), ("pm", "enable")):
            self.disabled.discard(args[-1])
            return "Success"
        if args[:2] == ("input", "keyevent"):
            self.focus = "android" if self.fail_home else self.role
            return ""
        if args[:2] == ("settings", "put"):
            self.settings[args[-2]] = args[-1]
            return ""
        if args[:2] == ("settings", "get"):
            return self.settings[args[-1]]
        raise AssertionError(args)


class SetupTests(unittest.TestCase):
    def setUp(self):
        wait = patch("device.time.sleep")
        wait.start()
        self.addCleanup(wait.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        assets = root / "assets"
        assets.mkdir()
        rows = []
        for pkg in (LAUNCHER, PLAYER):
            name = pkg + ".apk"
            (assets / name).write_bytes(pkg.encode())
            rows.append(dict(package=pkg, name=pkg, versionCode=3, file=name,
                             sha256=hashlib.sha256(pkg.encode()).hexdigest()))
        (assets / "catalog.json").write_text(json.dumps({"launchers": rows[:1], "apps": rows[1:]}))
        self.tv = AndroidStub(root)
        self.plan = dict(device=BOX, serial=self.tv.serial, launcher=LAUNCHER, apps=[PLAYER],
                         cleanup=True, voice=True, phone=True, animations=True)

    def test_discovery_only_adds_advertised_lan_devices(self):
        rows = self.tv.devices()
        self.assertEqual([x["state"] for x in rows], ["device", "unauthorized", "discovered"])
        self.assertTrue(rows[0]["compatible"])
        self.assertEqual(rows[2]["advertisedSerial"], "other")
        self.assertFalse(rows[2]["compatible"])

    def test_private_endpoint(self):
        self.assertEqual(local_address("192.168.25.4"), "192.168.25.4:5555")
        self.assertEqual(local_address("[fd00::7]:4321"), "[fd00::7]:4321")
        for bad in ["127.0.0.1:8080", "224.0.0.1", "8.8.8.8:5555", "1.1.1.1 & echo x",
                    "192.168.1.2:65536", "127.1", "untrusted.example", None]:
            with self.subTest(bad=bad), self.assertRaises(DeviceError):
                local_address(bad)

    def test_apply_and_rerun(self):
        first = self.tv.apply(self.plan, lambda _: None)
        self.assertEqual(first["disabled"], 19)
        self.assertEqual((self.tv.role, self.tv.focus), (LAUNCHER, LAUNCHER))
        self.assertEqual(len(self.tv.settings), 3)
        self.tv.versions[PLAYER] = 200
        self.assertEqual(self.tv.apply(self.plan, lambda _: None), first)
        self.assertEqual(self.tv.installations, [LAUNCHER, PLAYER])
        self.assertEqual(self.tv.versions[PLAYER], 200)

    def test_wrong_device_or_damaged_payload_never_mutates(self):
        self.plan["serial"] = "different"
        with self.assertRaisesRegex(DeviceError, "изменилось"):
            self.tv.apply(self.plan, lambda _: None)
        (self.tv.assets / (PLAYER + ".apk")).write_bytes(b"damaged")
        with self.assertRaisesRegex(DeviceError, "сумма"):
            self.tv.apply(self.plan, lambda _: None)
        self.assertEqual(self.tv.installations, [])
        self.assertFalse(self.tv.disabled)

    def test_failed_home_restores_operator_and_previous_role(self):
        self.tv.fail_home = True
        self.tv.versions["other.launcher"] = 2
        self.tv.role = "other.launcher"
        with self.assertRaisesRegex(DeviceError, "Домой"):
            self.tv.apply(self.plan, lambda _: None)
        self.assertEqual(self.tv.role, "other.launcher")
        self.assertEqual(self.tv.disabled, set())
        self.assertEqual(self.tv.installations, [LAUNCHER])

    def test_delayed_home_redirect_after_install_is_detected(self):
        original_run = self.tv._run
        checks = []

        def hijack(*args, **kwargs):
            if args[-3:] == ("dumpsys", "activity", "activities") and PLAYER in self.tv.installations:
                checks.append(1)
                if len(checks) > 1:
                    self.tv.focus = "other.launcher"
            return original_run(*args, **kwargs)

        self.tv._run = hijack
        self.tv.disabled.add(PHONE)
        with self.assertRaisesRegex(DeviceError, "перехватывает"):
            self.tv.apply(self.plan, lambda _: None)
        self.assertEqual(self.tv.disabled, {PHONE})
        self.assertEqual(self.tv.role, KION)

    def test_cleanup_can_be_skipped(self):
        self.plan.update(cleanup=False, voice=False, phone=False, animations=False, apps=[])
        result = self.tv.apply(self.plan, lambda _: None)
        self.assertEqual(self.tv.disabled, {KION})  # This firmware still gives KION priority.
        self.assertEqual(result["apps"], 0)
        self.assertFalse(self.tv.settings)


if __name__ == "__main__":
    unittest.main()
