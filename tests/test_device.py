import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from device import CLEANUP, COMMON_CLEANUP, KION, OEM_TOOLS, PHONE, PROJECTIVY, SETUP_EXTRAS, VOICE, DeviceError, Toolkit, local_address


BOX = "192.168.1.25:5555"
LAUNCHER = "app.launcher"
OLD = "app.previous"
PLAYER = "app.player"


class AndroidStub(Toolkit):
    """Models the firmware's higher priority KION HOME while its package is enabled."""
    def __init__(self, root):
        super().__init__(root)
        self.versions = {"android": 30, KION: 2, **dict.fromkeys((*CLEANUP, VOICE, PHONE), 1)}
        self.system = set(self.versions)
        self.disabled = set()
        self.role = KION
        self.focus = KION
        self.settings = {}
        self.installations = []
        self.removals = []
        self.fail_home = False
        self.serial = "test-serial"
        self.model, self.product = "DV9135", "DV9135-KRM"
        self.setup_complete = "1"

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
            return {"ro.product.model": self.model, "ro.product.device": self.product, "ro.serialno": self.serial}[args[1]]
        if args == ("am", "get-current-user"):
            return "0"
        if args in (("settings", "get", "global", "device_provisioned"),
                    ("settings", "--user", "0", "get", "secure", "user_setup_complete")):
            return self.setup_complete
        if args[:3] == ("pm", "list", "packages"):
            packages = self.versions if args[-1] == "0" else [p for p in self.versions if p == args[-1]]
            if "--show-versioncode" in args:
                return "\n".join(f"package:{p} versionCode:{self.versions[p]}" for p in packages)
            return "\n".join(f"package:{p}" for p in packages
                             if ("-d" not in args or p in self.disabled)
                             and ("-e" not in args or p not in self.disabled)
                             and ("-3" not in args or p not in self.system))
        if args[:5] == ("pm", "uninstall", "-k", "--user", "0"):
            pkg = args[-1]
            assert pkg not in self.system and self.role == self.focus == LAUNCHER
            self.removals.append(pkg)
            del self.versions[pkg]
            self.disabled.discard(pkg)
            return "Success"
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
        for pkg in (LAUNCHER, OLD, PLAYER):
            name = pkg + ".apk"
            (assets / name).write_bytes(pkg.encode())
            rows.append(dict(package=pkg, name=pkg, versionCode=3, file=name,
                             sha256=hashlib.sha256(pkg.encode()).hexdigest()))
        (assets / "catalog.json").write_text(json.dumps({"launchers": rows[:2], "apps": rows[2:]}))
        self.tv = AndroidStub(root)
        self.plan = dict(device=BOX, serial=self.tv.serial, launcher=LAUNCHER, apps=[PLAYER],
                         cleanup=True, voice=True, phone=True, animations=True)

    def previous(self, package=OLD):
        self.tv.role = self.tv.focus = package
        self.tv.versions[package] = 3
        self.plan["previousLauncher"] = package
        self.plan["previousRemovable"] = True

    def test_apps_only_does_not_consult_home_or_apply_a_profile(self):
        plan = dict(scenario="apps", device=BOX, serial=self.tv.serial, apps=[PLAYER])
        with patch("device.current_home", side_effect=AssertionError):
            self.assertEqual(self.tv.apply(plan, lambda _: None), {"apps": 1})
            self.tv.apply(plan, lambda _: None)
        self.assertEqual(self.tv.installations, [PLAYER])
        self.assertEqual((self.tv.role, self.tv.focus), (KION, KION))
        self.assertFalse(self.tv.removals or self.tv.disabled or self.tv.settings)
        for invalid in ({"cleanup": True}, {"launcher": LAUNCHER}, {"apps": []}, {"scenario": "unknown"}):
            with self.subTest(invalid=invalid), self.assertRaises(DeviceError):
                self.tv.apply({**plan, **invalid}, lambda _: None)

    def test_launcher_only_skips_optimization_and_other_apps(self):
        plan = dict(scenario="launcher", device=BOX, serial=self.tv.serial, launcher=LAUNCHER)
        self.tv.apply(plan, lambda _: None)
        self.assertEqual(self.tv.installations, [LAUNCHER])
        self.assertEqual(self.tv.disabled, {KION})
        self.assertFalse(self.tv.settings)

    def test_dv8235_profile_follows_live_model_and_selects_only_its_packages(self):
        self.tv.model, self.tv.product = "DV8235", "SDMC_DV8235"
        self.tv.versions[PROJECTIVY] = 76
        self.tv.focus = PROJECTIVY  # KION still owns the Android role.
        self.plan.update(model="DV8235", launcher=PROJECTIVY, previousLauncher=KION, previousRemovable=False, apps=[])
        for pkg in (*COMMON_CLEANUP, VOICE):
            if pkg != "com.ref.hookendchecker":
                self.tv.disabled.add(pkg)
        critical = {"com.sdmc.GlobalKey", "com.sdmc.bluetoothconnect", "com.sdmc.standbyserver",
                    "com.sdmc.networkmonitor", "com.sdmc.cleardataservice", "com.droidlogic.otaupgrade",
                    "com.google.android.youtube.tv", "com.android.vending", "com.alphainventor.filemanager"}
        self.tv.versions.update(dict.fromkeys(critical, 1))
        self.assertTrue(self.tv.devices()[0]["compatible"])
        self.assertIn(PROJECTIVY, self.tv.launcher_state(BOX, self.tv.serial)["installed"])
        first = self.tv.apply(self.plan, lambda _: None)
        self.assertEqual((first["disabled"], first["newlyDisabled"]), (14, 3))
        self.assertEqual(self.tv.disabled, {*COMMON_CLEANUP, KION, VOICE, PHONE})
        self.assertEqual((self.tv.role, self.tv.focus), (PROJECTIVY, PROJECTIVY))
        self.assertFalse(self.tv.removals or self.tv.installations)
        self.plan.update(previousLauncher=PROJECTIVY, previousRemovable=True, operatorTools=True)
        second = self.tv.apply(self.plan, lambda _: None)
        self.assertEqual((second["disabled"], second["newlyDisabled"]), (16, 2))
        self.assertTrue(set(OEM_TOOLS) <= self.tv.disabled)
        self.assertFalse(critical & self.tv.disabled)
        self.assertEqual(self.tv.apply(self.plan, lambda _: None)["newlyDisabled"], 0)

    def test_dv8235_requires_matching_model_and_product(self):
        self.tv.model, self.tv.product = "DV8235", "DV9135-KRM"
        self.plan["model"] = "DV8235"
        self.assertFalse(self.tv.devices()[0]["compatible"])
        with self.assertRaisesRegex(DeviceError, "изменилось"):
            self.tv.apply(self.plan, lambda _: None)
        self.tv.product = "SDMC_DV8235"
        self.plan["model"] = "DV9135"
        with self.assertRaisesRegex(DeviceError, "изменилось"):
            self.tv.apply(self.plan, lambda _: None)
        self.assertFalse(self.tv.installations or self.tv.disabled)

    def test_dv8235_keeps_first_setup_components_until_provisioned(self):
        self.tv.model, self.tv.product = "DV8235", "SDMC_DV8235"
        self.tv.setup_complete = "0"
        self.plan["model"] = "DV8235"
        self.tv.apply(self.plan, lambda _: None)
        self.assertFalse(set(SETUP_EXTRAS) & self.tv.disabled)
        self.assertIn(KION, self.tv.disabled)

    def test_preview_reads_only_and_prefers_owner_role_over_kion(self):
        self.previous()
        self.tv.versions[LAUNCHER] = 3
        info = self.tv.launcher_state(BOX, self.tv.serial)
        self.assertEqual(info, dict(current=OLD, removable=True, installed=[LAUNCHER, OLD]))
        self.assertFalse(self.tv.disabled or self.tv.removals or self.tv.installations)
        with self.assertRaisesRegex(DeviceError, "изменилось"):
            self.tv.launcher_state(BOX, "different")

    def test_replace_only_current_launcher_then_rerun(self):
        self.previous()
        self.tv.versions["other.home"] = 4
        self.tv.versions[LAUNCHER] = 8
        result = self.tv.apply(self.plan, lambda _: None)
        self.assertEqual(result["removedLauncher"], OLD)
        self.assertEqual(self.tv.removals, [OLD])
        self.assertIn("other.home", self.tv.versions)
        self.assertEqual(self.tv.versions[LAUNCHER], 8)
        self.assertEqual(self.tv.role, LAUNCHER)
        self.plan["previousLauncher"] = LAUNCHER
        self.assertEqual(self.tv.apply(self.plan, lambda _: None)["removedLauncher"], "")
        self.assertEqual(self.tv.removals, [OLD])

    def test_system_home_is_retained_and_unknown_third_party_home_can_be_replaced(self):
        self.previous("vendor.home")
        self.tv.system.add("vendor.home")
        self.plan["previousRemovable"] = False
        self.assertFalse(self.tv.launcher_state(BOX, self.tv.serial)["removable"])
        self.assertFalse(self.tv.apply(self.plan, lambda _: None)["removedLauncher"])
        self.assertIn("vendor.home", self.tv.versions)
        self.previous("outside.catalog")
        self.assertEqual(self.tv.apply(self.plan, lambda _: None)["removedLauncher"], "outside.catalog")
        self.assertIn("vendor.home", self.tv.versions)

    def test_stale_preview_or_failed_home_never_removes_previous(self):
        self.previous()
        self.plan["previousLauncher"] = "unrelated.package"
        with self.assertRaisesRegex(DeviceError, "изменился"):
            self.tv.apply(self.plan, lambda _: None)
        self.plan["previousLauncher"] = OLD
        self.plan["previousRemovable"] = False
        with self.assertRaisesRegex(DeviceError, "изменился"):
            self.tv.apply(self.plan, lambda _: None)
        self.assertFalse(self.tv.installations)
        self.plan["previousRemovable"] = True
        self.tv.fail_home = True
        with self.assertRaisesRegex(DeviceError, "Домой"):
            self.tv.apply(self.plan, lambda _: None)
        self.assertEqual(self.tv.role, OLD)
        self.assertIn(OLD, self.tv.versions)
        self.assertFalse(self.tv.removals)

    def test_intercepting_previous_home_and_failed_uninstall_are_retryable(self):
        self.previous()
        original_run = self.tv._run
        def intercept(*args, **kwargs):
            if "uninstall" in args:
                return "Failure [DELETE_FAILED_INTERNAL_ERROR]"
            out = original_run(*args, **kwargs)
            if args[-1] == "KEYCODE_HOME" and OLD not in self.tv.disabled:
                self.tv.focus = OLD
            return out
        self.tv._run = intercept
        with self.assertRaisesRegex(DeviceError, "остался установлен"):
            self.tv.apply(self.plan, lambda _: None)
        self.assertEqual((self.tv.role, self.tv.focus), (OLD, OLD))
        self.assertFalse(self.tv.disabled)
        self.tv._run = original_run
        self.assertEqual(self.tv.apply(self.plan, lambda _: None)["removedLauncher"], OLD)

    def test_on_demand_download_cleanup_and_skip_installed(self):
        catalog_file = self.tv.assets / "catalog.json"
        catalog = json.loads(catalog_file.read_text())
        app = next(row for row in catalog["apps"] if row["package"] == PLAYER)
        body = PLAYER.encode()
        app.update(file="apks/" + PLAYER + ".apk", size=len(body))
        catalog_file.write_text(json.dumps(catalog))
        self.tv.portable_assets = self.tv.assets
        plan = dict(scenario="apps", device=BOX, serial=self.tv.serial, apps=[PLAYER])
        run = self.tv._run
        observed = []
        def capture(*args, **kwargs):
            if args[2:3] == ("install",):
                path = Path(args[-1])
                observed.append(path)
                self.assertEqual(path.read_bytes(), body)
                if len(observed) == 1:
                    raise DeviceError("disconnect")
            return run(*args, **kwargs)
        with patch.object(self.tv, "_run", side_effect=capture), patch("apk_store.github", side_effect=[
                io.BytesIO(b"x" * len(body)), io.BytesIO(body), io.BytesIO(body)]) as fetch:
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                self.tv.apply(plan, lambda _: None)
            with self.assertRaisesRegex(DeviceError, "disconnect"):
                self.tv.apply(plan, lambda _: None)
            self.assertFalse(observed[0].parent.exists())
            self.assertEqual(self.tv.apply(plan, lambda _: None), {"apps": 1})
            self.assertFalse(observed[1].parent.exists())
            self.assertEqual(self.tv.apply(plan, lambda _: None), {"apps": 1})
            self.assertEqual(fetch.call_count, 3)
            self.assertTrue(all(call.args[0].endswith("/" + PLAYER + ".apk") for call in fetch.call_args_list))

    def test_conflicting_third_party_home_evidence_never_selects_an_app_to_remove(self):
        self.previous()
        original_run = self.tv._run
        def conflict(*args, **kwargs):
            if "resolve-activity" in args and "-p" not in args and self.tv.role == OLD:
                return "another.home/.Home"
            return original_run(*args, **kwargs)
        self.tv._run = conflict
        info = self.tv.launcher_state(BOX, self.tv.serial)
        self.assertEqual((info["current"], info["removable"]), ("", False))
        self.plan.update(previousLauncher="", previousRemovable=False)
        self.tv.apply(self.plan, lambda _: None)
        self.assertFalse(self.tv.removals)

    def test_failed_home_after_confirmed_removal_reports_partial_result(self):
        self.previous()
        original_run = self.tv._run
        def delayed_failure(*args, **kwargs):
            output = original_run(*args, **kwargs)
            if "uninstall" in args:
                self.tv.fail_home = True
            return output
        self.tv._run = delayed_failure
        with self.assertRaisesRegex(DeviceError, "удалён.*Домой"):
            self.tv.apply(self.plan, lambda _: None)
        self.assertEqual(self.tv.removals, [OLD])
        self.assertEqual(self.tv.role, LAUNCHER)

    def test_discovery_only_adds_advertised_lan_devices(self):
        rows = self.tv.devices()
        self.assertEqual([x["state"] for x in rows], ["device", "unauthorized", "discovered", "pairing"])
        self.assertTrue(rows[0]["compatible"])
        self.assertEqual(rows[2]["advertisedSerial"], "other")
        self.assertFalse(rows[2]["compatible"])

    def test_pair_only_active_advertisement_and_code(self):
        pair = "192.168.1.12:10000"
        with patch.object(self.tv, "devices", return_value=[dict(id=pair, state="pairing")]), \
                patch.object(self.tv, "_run", return_value="Successfully paired to " + pair) as run:
            for address, code in ((pair, "12x456"), (BOX, "123456")):
                with self.assertRaises(DeviceError):
                    self.tv.pair(address, code)
            run.assert_not_called()
            self.assertIn("выполнено", self.tv.pair(pair, "012345"))
            run.assert_called_once_with("pair", pair, input_text="012345\n", timeout=15)

    def test_private_endpoint(self):
        self.assertEqual(local_address("192.168.25.4"), "192.168.25.4:5555")
        self.assertEqual(local_address(" 192.168.25.4:43210 "), "192.168.25.4:43210")
        self.assertEqual(local_address("[fd00::7]:4321"), "[fd00::7]:4321")
        for bad in ["127.0.0.1:8080", "224.0.0.1", "8.8.8.8:5555", "1.1.1.1 & echo x",
                    "192.168.1.2:65536", "192.168.1.2:", "127.1", "untrusted.example", None]:
            with self.subTest(bad=bad), self.assertRaises(DeviceError):
                local_address(bad)

    def test_manual_connect_displays_only_custom_ports(self):
        for port in ("5555", "43210"):
            address = "192.168.25.4:" + port
            typed = address.removesuffix(":5555")
            with self.subTest(port=port), patch.object(self.tv, "_run", return_value="connected to " + address) as run:
                self.assertEqual(self.tv.connect(typed), f"ADB подключился к {typed}.")
                run.assert_called_once_with("connect", address, timeout=12)
                run.side_effect = DeviceError("Connection refused: " + address)
                with self.assertRaises(DeviceError) as failure:
                    self.tv.connect(typed)
                self.assertEqual(str(failure.exception), "Connection refused: " + typed)

    def test_apply_and_rerun(self):
        first = self.tv.apply(self.plan, lambda _: None)
        self.assertEqual(first["disabled"], 19)
        self.assertEqual((self.tv.role, self.tv.focus), (LAUNCHER, LAUNCHER))
        self.assertEqual(len(self.tv.settings), 3)
        self.tv.versions[PLAYER] = 200
        self.assertEqual(first["newlyDisabled"], 19)
        self.assertEqual(self.tv.apply(self.plan, lambda _: None), {**first, "newlyDisabled": 0})
        self.assertEqual(self.tv.installations, [LAUNCHER, PLAYER])
        self.assertEqual(self.tv.versions[PLAYER], 200)

    def test_wrong_device_or_damaged_payload_never_mutates(self):
        self.plan["serial"] = "different"
        with self.assertRaisesRegex(DeviceError, "изменилось"):
            self.tv.apply(self.plan, lambda _: None)
        self.plan["serial"] = self.tv.serial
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
