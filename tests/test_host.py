import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import segno

from app import LocalApp


class FixtureBox:
    def __init__(self):
        self.started = threading.Event()
        self.finish = threading.Event()

    def devices(self):
        return []

    def launcher_state(self, device, serial):
        return {"current": "example.home", "removable": True, "installed": ["example.home"]}

    def apply(self, plan, emit, on_setup=None):
        emit("Проверка")
        if on_setup:
            on_setup("Завершите настройку на телевизоре")
        self.started.set()
        self.finish.wait(3)
        return {"launcher": "TV", "apps": len(plan["apps"])}


class LocalAppTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        assets = root / "assets"
        assets.mkdir()
        (assets / "catalog.json").write_text(json.dumps({
            "launchers": [{"package": "example.home"}], "apps": []
        }))
        (assets / "OEMClient.apk").write_bytes(b"fixture")
        web = root / "web"
        web.mkdir()
        (web / "index.html").write_text("toolkit")
        self.box = FixtureBox()
        self.server = LocalApp(root, web, self.box)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.box.finish.set)

    def request(self, method, path, body=None, headers=None, port=None):
        conn = http.client.HTTPConnection("127.0.0.1", port or self.server.server_port, timeout=3)
        try:
            conn.request(method, path, None if body is None else json.dumps(body), headers or {})
            reply = conn.getresponse()
            return reply.status, reply.read()
        finally:
            conn.close()

    def test_only_local_session_can_read_device_state(self):
        auth = {"X-Toolkit-Token": self.server.token}
        self.assertEqual(self.request("GET", "/api/devices")[0], 403)
        self.assertEqual(self.request("GET", "/api/devices", headers={**auth, "Host": "invalid.local"})[0], 403)
        self.assertEqual(self.request("GET", "/api/devices", headers={**auth, "Origin": "https://invalid.local"})[0], 403)
        self.assertEqual(self.request("GET", "/api/devices", headers=auth)[0], 200)
        self.assertEqual(self.request("GET", "/%2e%2e/assets/catalog.json")[0], 404)
        self.assertEqual(self.request("GET", "/files/OEMClient.apk"), (200, b"fixture"))

    def test_lan_opens_directly_and_stops_from_desktop(self):
        desktop = {"X-Toolkit-Token": self.server.token, "Content-Type": "application/json"}
        mobile = {"Content-Type": "application/json"}
        self.assertIsNone(self.server.phone.listener)
        with patch("phone.local_interfaces", return_value=["127.0.0.1"]), patch("phone.PhoneServer.verify_request", return_value=True):
            self.assertEqual(self.request("POST", "/api/phone/start", {}, mobile)[0], 403)
            self.assertEqual(self.request("POST", "/api/phone/start", {"address": "8.8.8.8"}, desktop)[0], 400)
            status, body = self.request("POST", "/api/phone/start", {}, desktop)
            self.assertEqual(status, 200)
            offer = json.loads(body)
            listener = self.server.phone.listener
            port = listener.server_port
            self.assertEqual(offer["url"], listener.origin + "/")
            self.assertEqual(set(offer), {"address", "addresses", "url", "qr"})
            self.assertEqual(offer["qr"], segno.make_qr(offer["url"]).png_data_uri(scale=5))
            self.assertEqual(self.request("GET", "/", port=port)[0], 200)
            self.assertEqual(self.request("GET", "/api/catalog", port=port)[0], 200)
            self.assertEqual(self.request("GET", "/api/devices", port=port)[0], 200)
            self.assertEqual(self.request("GET", "/api/update", port=port)[0], 403)
            for action in ("access", "check", "restart"):
                self.assertEqual(self.request("POST", "/api/update/" + action, {}, mobile, port)[0], 403)
            self.assertEqual(self.request("GET", "/files/OEMClient.apk", port=port), (200, b"fixture"))
            status, preview = self.request("POST", "/api/launcher-state", {"device": "usb", "serial": "demo"}, mobile, port)
            self.assertEqual((status, json.loads(preview)["current"]), (200, "example.home"))
            plan = dict(device="usb", serial="demo", model="DV8235", launcher="example.home",
                        previousLauncher="example.home", previousRemovable=True, apps=[],
                        cleanup=False, voice=False, phone=False, animations=False)
            status, body = self.request("POST", "/api/apply", plan, mobile, port)
            self.assertEqual(status, 202)
            self.assertTrue(self.box.started.wait(1))
            active = json.loads(self.request("GET", "/api/active-job", port=port)[1])
            self.assertEqual(active["id"], json.loads(body)["id"])
            self.assertEqual(self.request("POST", "/api/phone/stop", {}, mobile, port)[0], 403)
            self.assertEqual(self.request("POST", "/api/phone/start", {}, mobile, port)[0], 403)
            renewed = json.loads(self.request("POST", "/api/phone/start", {}, desktop)[1])
            self.assertEqual(renewed["url"], offer["url"])
            self.assertEqual(self.request("POST", "/api/phone/stop", {}, desktop)[0], 200)
            self.assertIsNone(self.server.phone.listener)
            with self.assertRaises(OSError):
                self.request("GET", "/api/catalog", port=port)

    def test_other_websites_cannot_call_the_lan_api(self):
        with patch("phone.local_interfaces", return_value=["127.0.0.1"]), patch("phone.PhoneServer.verify_request", return_value=True):
            self.server.phone.start()
            port = self.server.phone.listener.server_port
            self.assertEqual(self.request("GET", "/api/devices", headers={"Host": "invalid.local"}, port=port)[0], 403)
            for headers in ({"Origin": "https://example.org"}, {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
                self.assertEqual(self.request("GET", "/api/catalog", headers=headers, port=port)[0], 403)
                self.assertEqual(self.request("POST", "/api/apply", {}, {"Content-Type": "application/json", **headers}, port)[0], 403)
            self.assertEqual(self.request("GET", "/", headers={"Sec-Fetch-Site": "cross-site"}, port=port)[0], 200)
            self.assertEqual(self.request("POST", "/api/apply", {}, {"Content-Type": "text/plain"}, port)[0], 400)

    def test_update_restart_waits_for_box_and_blocks_new_jobs(self):
        headers = {"X-Toolkit-Token": self.server.token, "Content-Type": "application/json"}
        self.server.updater = Mock()
        self.server.updater.snapshot.return_value = {"phase": "ready"}
        self.server.close_window = Mock()
        with patch("app.installed", return_value=Path("example")), patch("app.launch_release") as launch:
            self.server.runs.job = {"status": "running"}
            self.assertEqual(self.request("POST", "/api/update/restart", {}, headers)[0], 400)
            launch.assert_not_called()
            self.server.runs.job = {"status": "done"}
            self.assertEqual(self.request("POST", "/api/update/restart", {}, headers)[0], 200)
            launch.assert_called_once()
            self.assertTrue(self.server.runs.restarting)

    def test_lampa_job_resumes_with_selected_player_and_exact_bundle(self):
        auth = {"X-Toolkit-Token": self.server.token, "Content-Type": "application/json"}
        apps = ["top.rootu.lampa", "ru.yourok.torrserve"]
        self.server.runs.apps.update(apps)
        plan = dict(scenario="lampa", player="vimu", device="usb", model="DV8235", serial="demo")
        status, _ = self.request("POST", "/api/apply", plan, auth)
        self.assertEqual(status, 202)
        self.assertTrue(self.box.started.wait(1))
        active = json.loads(self.request("GET", "/api/active-job", headers=auth)[1])["plan"]
        self.assertEqual((active["scenario"], active["player"], active["apps"]), ("lampa", "vimu", apps))
        self.assertNotIn("launcher", active)

    def test_apply_requires_valid_choices_and_runs_once(self):
        auth = {"X-Toolkit-Token": self.server.token, "Content-Type": "application/json"}
        plan = dict(device="usb", serial="demo", model="DV9135", launcher="example.home", previousLauncher="example.home", previousRemovable=True, apps=[],
                    cleanup=True, voice=False, phone=False, animations=True)
        self.assertEqual(self.request("POST", "/api/launcher-state", plan)[0], 403)
        status, preview = self.request("POST", "/api/launcher-state", plan, auth)
        self.assertEqual((status, json.loads(preview)["current"]), (200, "example.home"))
        self.assertEqual(self.request("POST", "/api/apply", {**plan, "previousLauncher": None}, auth)[0], 400)
        self.assertEqual(self.request("POST", "/api/apply", {**plan, "apps": ["outside"]}, auth)[0], 400)
        status, body = self.request("POST", "/api/apply", plan, auth)
        self.assertEqual(status, 202)
        self.assertTrue(self.box.started.wait(1))
        self.assertEqual(self.request("POST", "/api/apply", plan, auth)[0], 400)
        status, job = self.request("GET", "/api/jobs/" + json.loads(body)["id"], headers=auth)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(job)["messages"], ["Проверка"])
        self.assertIn("телевизоре", json.loads(job)["setupPrompt"])
        active = json.loads(self.request("GET", "/api/active-job", headers=auth)[1])
        self.assertEqual((active["id"], active["plan"]["model"]), (json.loads(body)["id"], "DV9135"))
