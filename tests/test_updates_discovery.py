import hashlib
import io
import json
import socket
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request

from discovery import LanDiscovery, adb_listener, lan_hosts
from updater import ARCHIVE, EXE, ReleaseRedirect, Updater, installed, stage_release


class DiscoveryTests(unittest.TestCase):
    def test_scoped_networks_and_neighbors(self):
        hosts = lan_hosts([dict(address="192.168.3.8", prefix=16, neighbors=["192.168.4.10", "8.8.8.8"]),
                           dict(address="8.8.8.9", prefix=24, neighbors=[])])
        self.assertIn("192.168.4.10", hosts)
        self.assertIn("192.168.3.254", hosts)
        self.assertNotIn("192.168.3.8", hosts)
        self.assertEqual(len(hosts), 254)

    def test_only_adb_greeting_is_recognized(self):
        cmd = int.from_bytes(b"AUTH", "little")
        for reply, result in [(struct.pack("<6I", cmd, 1, 0, 20, 0, cmd ^ 0xffffffff), True),
                              (b"HTTP/1.1 200 OK", False)]:
            client, peer = socket.socketpair()
            with self.subTest(reply=reply), client, peer, patch("socket.create_connection", return_value=client):
                peer.sendall(reply)
                peer.shutdown(socket.SHUT_WR)
                self.assertEqual(adb_listener("192.168.3.4"), result)
                self.assertEqual(peer.recv(4), b"CNXN")

    def test_snapshot_merges_and_coalesces_clients(self):
        discovery = LanDiscovery()
        discovery.found = [{"id": "192.168.1.50:5555"}]
        with patch("discovery.threading.Thread") as thread:
            self.assertEqual(discovery.snapshot(discovery.found)["devices"], discovery.found)
            self.assertTrue(discovery.snapshot([], refresh=True)["searching"])
            thread.assert_called_once()


class UpdateTests(unittest.TestCase):
    def archive(self, extra=None):
        buf = io.BytesIO()
        entries = {EXE: b"binary", "VERSION": b"1.10.0", "tools/adb.exe": b"adb", "assets/catalog.json": b"{}"}
        with zipfile.ZipFile(buf, "w") as bundle:
            for name, value in {**entries, **(extra or {})}.items():
                bundle.writestr(name, value)
        raw = buf.getvalue()
        return raw, dict(id=7, name=ARCHIVE, state="uploaded", size=len(raw),
                         digest="sha256:" + hashlib.sha256(raw).hexdigest())

    def test_release_check_download_verify_stage_and_select(self):
        raw, asset = self.archive()
        metadata = dict(tag_name="v1.10.0", assets=[asset])
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            with patch("updater.github", side_effect=[
                    io.BytesIO(json.dumps(metadata).encode()), io.BytesIO(raw)]):
                updater = Updater(cache)
                updater._check()
                self.assertEqual(updater.snapshot()["phase"], "ready")
            self.assertEqual((installed(cache) / EXE).read_bytes(), b"binary")
            for extra, corrupt in [({}, True), ({"../outside": b"no"}, False), ({"VERSION": b"1.5.0"}, False)]:
                body, asset = self.archive(extra)
                if corrupt:
                    body = body[:-1]
                with self.assertRaises(ValueError):
                    stage_release(cache, "v1.10.0", asset, io.BytesIO(body), lambda _: None)
            self.assertEqual([p.name for p in cache.iterdir()], ["v1.10.0"])

    def test_redirect_keeps_token_only_on_original_request(self):
        req = Request("https://api.github.com/repos/example")
        req.add_unredirected_header("Authorization", "Bearer dummy")
        handler = ReleaseRedirect()
        dest = handler.redirect_request(req, None, 302, "", {}, "https://release-assets.githubusercontent.com/download")
        self.assertNotIn("Authorization", dict(dest.header_items()))
        with self.assertRaises(ValueError):
            handler.redirect_request(req, None, 302, "", {}, "https://example.org/download")
