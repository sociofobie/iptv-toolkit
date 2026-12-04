import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from device import DeviceError, scenario_plan
from lampa import (ETOR, JUST, LAMPA, TORRSERVE, VIMU, backup_workspace, configure_lampa,
                   resolve_player, setup_server, viewing_settings)


class LampaTests(unittest.TestCase):
    def test_scoped_plan_and_player_dependency(self):
        for choice, expected in (("just", [LAMPA, TORRSERVE, JUST]), ("vimu", [LAMPA, TORRSERVE])):
            plan = scenario_plan({"scenario": "lampa", "player": choice})
            self.assertEqual(plan["apps"], expected)
            self.assertFalse(any(plan[k] for k in ("cleanup", "voice", "phone", "animations")))
            self.assertEqual(scenario_plan(plan), plan)
        for invalid in ({"apps": ["outside"]}, {"player": "unlisted"}, {"operatorTools": True}):
            with self.subTest(invalid=invalid), self.assertRaises(DeviceError):
                scenario_plan({"scenario": "lampa", "player": "just", **invalid})

    def test_plugins_merge_preserves_user_entries_and_is_repeatable(self):
        legacy = "https://example.org/legacy.js"
        custom = {"url": "https://example.org/custom.js", "status": 0, "name": "Custom"}
        initial = {"plugins": json.dumps([legacy, custom, {"url": ETOR, "status": 0}])}
        profile = viewing_settings(initial)
        self.assertEqual(json.loads(profile["plugins"]), [legacy, custom, {"url": ETOR, "status": 1}])
        self.assertEqual(viewing_settings(profile), profile)
        self.assertEqual(len(json.loads(viewing_settings({})["plugins"])), 1)
        with self.assertRaises(RuntimeError):
            viewing_settings({"plugins": "invalid-data"})

    def test_installed_vimu_variant_is_selected_without_opening_store(self):
        shell = Mock(side_effect=["No activity found", VIMU[1] + "/.Video"])
        self.assertEqual(resolve_player(shell, "vimu"), VIMU[1])
        self.assertEqual(shell.call_count, 2)

    def test_jackett_uses_existing_or_free_address_and_keeps_keys_with_their_server(self):
        private = {"jackett_url": "https://one.example", "jackett_key": "test-key"}
        cases = [
            ({}, "", {}),
            ({**private, "parser_use_link": "both"}, "_two", {}),
            ({"jackett_url_two": "jac.red/", "jackett_key_two": "existing"}, "_two", {}),
            ({**private, "jackett_url_two": "https://two.example", "jackett_key_two": "old"},
             "_two", {"jackett_key_two": "false"}),
        ]
        for current, slot, keys in cases:
            with self.subTest(current=current):
                profile = viewing_settings(current)
                self.assertEqual(profile["parser_torrent_type"], "jackett")
                self.assertEqual(profile["parser_use_link"], "two" if slot else "one")
                self.assertEqual(profile["jackett_url" + slot], "https://jac.red")
                self.assertEqual({k: v for k, v in profile.items() if k.startswith("jackett_key")}, keys)
                if slot:
                    self.assertNotIn("jackett_url", profile)
                saved = {**current, **profile}
                self.assertEqual({**saved, **viewing_settings(saved)}, saved)

    def test_server_read_modify_verify_preserves_other_settings(self):
        run = Mock(side_effect=["35991", ""])
        settings = {"EnableRutorSearch": False, "CacheSize": 999, "Torznab": {"Enabled": True}}
        updated = {**settings, "EnableRutorSearch": True}
        with patch("lampa.server_request", side_effect=[
                b"MatriX.145", json.dumps(settings).encode(), b"", json.dumps(updated).encode()]) as request:
            self.assertEqual(setup_server(run, "7", Mock(return_value="0"), Mock(), None), "MatriX.145")
        self.assertEqual(request.call_args_list[2].args, (35991, "/settings", {"action": "set", "sets": updated}))
        run.assert_called_with("-t", "7", "forward", "--remove", "tcp:35991")

    def test_wrong_service_is_rejected_and_forward_removed(self):
        run = Mock(side_effect=["35991", ""])
        with patch("lampa.server_request", return_value=b"<html/>"), self.assertRaises(RuntimeError):
            setup_server(run, "7", Mock(), Mock(), None)
        run.assert_called_with("-t", "7", "forward", "--remove", "tcp:35991")

    def test_backup_workspace_restores_existing_directory_even_after_failure(self):
        sh = (shutil.which("sh") if os.name != "nt" else
              Path(os.environ["ProgramFiles"]) / "Git/bin/bash.exe")
        if not sh or not Path(sh).is_file():
            self.skipTest("POSIX shell required for the Android filesystem fixture")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backups = root / "LAMPA"
            backups.mkdir()
            (backups / "storage.backup").write_text("owner backup")
            def shell(*args):
                if args[:2] == ("mkdir", "-p"):
                    return ""
                return subprocess.run([sh, *args[1:]], cwd=tmp, capture_output=True,
                                      check=True, text=True).stdout.strip()
            with self.assertRaisesRegex(ValueError, "disconnect"):
                with backup_workspace(shell, "."):
                    self.assertFalse((backups / "storage.backup").exists())
                    (backups / "storage.backup").write_text("fresh export")
                    with self.assertRaisesRegex(RuntimeError, "уже начата"):
                        with backup_workspace(shell, "."):
                            self.fail("concurrent workspace")
                    raise ValueError("disconnect")
            self.assertEqual((backups / "storage.backup").read_text(), "owner backup")
            self.assertEqual(list(root.iterdir()), [backups])

    def test_lampa_requires_readback_of_web_and_native_settings(self):
        original = ({"url": "http://lampa.mx", "player": "old"}, {"plugins": "[]"})
        desired = ({"url": "http://lampa.mx", "player": JUST}, viewing_settings(original[1]))
        wrong_parser = (desired[0], {**desired[1], "jackett_url": "https://old.example"})
        for saved in (original, wrong_parser, desired):
            with self.subTest(saved=saved), patch("lampa.setup_server", return_value="MatriX.145"), \
                    patch("lampa.launch"), patch("lampa.screen", return_value=[]), \
                    patch("lampa.backup_workspace"), patch("lampa.apply_preferences") as apply, \
                    patch("lampa.export_settings", side_effect=[original, saved]):
                args = (Mock(), "7", Mock(return_value="30"), JUST, Mock())
                if saved is not desired:
                    with self.assertRaisesRegex(RuntimeError, "Повторное чтение"):
                        configure_lampa(*args)
                else:
                    self.assertEqual(configure_lampa(*args)["playerPackage"], JUST)
                self.assertEqual(apply.call_count, 2)
