import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def test_phone_pairing_is_one_use_and_desktop_controls_stay_local(self):
        auth = {"X-Toolkit-Token": self.server.token, "Content-Type": "application/json"}
        json_headers = {"Content-Type": "application/json"}
        with patch("phone.local_interfaces", return_value=["127.0.0.1"]), patch("phone.PhoneServer.verify_request", return_value=True):
            self.assertEqual(self.request("POST", "/api/phone/start", {}, json_headers)[0], 403)
            self.assertEqual(self.request("POST", "/api/phone/start", {"address": "8.8.8.8"}, auth)[0], 400)
            status, body = self.request("POST", "/api/phone/start", {}, auth)
            offer = json.loads(body)
            self.assertEqual(status, 200)
            self.assertTrue(offer["qr"].startswith("data:image/png;base64,"))
            port = self.server.phone.listener.server_port
            self.assertEqual(self.request("GET", "/", port=port)[0], 200)
            self.assertEqual(self.request("GET", "/files/OEMClient.apk", port=port)[0], 403)
            self.assertEqual(self.request("GET", "/api/devices", headers=auth, port=port)[0], 403)
            code = {"code": offer["code"]}
            self.assertEqual(self.request("POST", "/api/phone/pair", code, json_headers)[0], 403)
            self.assertEqual(self.request("POST", "/api/phone/pair", code, {**json_headers, "Origin": "https://example.org"}, port)[0], 403)
            status, token = self.request("POST", "/api/phone/pair", code, json_headers, port)
            self.assertEqual(status, 200)
            mobile = {**json_headers, "X-Toolkit-Token": json.loads(token)["token"]}
            self.assertEqual(self.request("POST", "/api/phone/pair", code, json_headers, port)[0], 400)
            self.assertEqual(self.request("GET", "/api/catalog", headers=mobile, port=port)[0], 200)
            self.assertEqual(self.request("GET", "/files/OEMClient.apk", headers=mobile, port=port), (200, b"fixture"))
            self.assertEqual(self.request("GET", "/api/devices", headers=mobile)[0], 403)
            self.assertEqual(self.request("POST", "/api/phone/start", {}, mobile, port)[0], 403)
            self.assertEqual(self.request("POST", "/api/phone/stop", {}, mobile, port)[0], 403)
            self.request("POST", "/api/phone/start", {}, auth)
            qr = {"ticket": self.server.phone.ticket}
            status, _ = self.request("POST", "/api/phone/pair", qr, json_headers, port)
            self.assertEqual(status, 200)
            self.assertEqual(self.request("GET", "/api/catalog", headers=mobile, port=port)[0], 403)
            self.assertEqual(self.request("POST", "/api/phone/stop", {}, auth)[0], 200)
            self.assertIsNone(self.server.phone.listener)

    def test_phone_code_expires_and_failed_attempts_require_new_code(self):
        with patch("phone.local_interfaces", return_value=["127.0.0.1"]):
            offer = self.server.phone.start()
            listener = self.server.phone.listener
            for _ in range(8):
                with self.assertRaises(ValueError):
                    self.server.phone.pair(listener, {"code": "invalid"})
            with self.assertRaisesRegex(ValueError, "новый"):
                self.server.phone.pair(listener, {"code": offer["code"]})
            offer = self.server.phone.start()
            with patch("phone.time.monotonic", return_value=self.server.phone.deadline):
                with self.assertRaisesRegex(ValueError, "новый"):
                    self.server.phone.pair(listener, {"code": offer["code"]})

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
