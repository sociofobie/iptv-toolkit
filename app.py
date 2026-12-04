"""Local Windows window and loopback transport for the Android TV setup wizard."""

import ctypes
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from device import PKG, PROJECTIVY, Toolkit, local_address, scenario_plan
from discovery import LanDiscovery
from phone import PhoneAccess
from updater import Updater, installed, launch_release


class ActiveRun:
    def __init__(self, toolkit, catalog):
        self.toolkit = toolkit
        self.launchers = {item["package"] for item in catalog["launchers"]} | {PROJECTIVY}
        self.apps = {item["package"] for item in catalog["apps"]}
        self.lock = threading.Lock()
        self.job = {}
        self.restarting = False

    def start(self, plan):
        plan = scenario_plan(plan)
        with_home = plan.get("scenario", "initial") in ("initial", "launcher")
        for field in ("device", "serial", "model"):
            if not isinstance(plan.get(field), str) or not 0 < len(plan[field]) <= 255:
                raise ValueError("Выберите приставку.")
        if with_home and (not isinstance(plan.get("launcher"), str) or plan["launcher"] not in self.launchers):
            raise ValueError("Выберите лаунчер из списка для этой приставки.")
        previous = plan.get("previousLauncher")
        if with_home and (not isinstance(previous, str) or len(previous) > 255 or (previous and not re.fullmatch(PKG, previous))
                or type(plan.get("previousRemovable")) is not bool):
            raise ValueError("Вернитесь к выбору лаунчера и проверьте текущий домашний экран.")
        apps = plan.get("apps")
        if not isinstance(apps, list) or not all(isinstance(p, str) and p in self.apps for p in apps):
            raise ValueError("Проверьте выбранные приложения.")
        if len(apps) != len(set(apps)):
            raise ValueError("В списке есть повторяющиеся приложения.")
        if not all(type(plan.get(k)) is bool for k in ("cleanup", "voice", "phone", "animations")):
            raise ValueError("Проверьте параметры оптимизации.")
        if type(plan.get("operatorTools", False)) is not bool or (plan.get("operatorTools") and plan["model"] != "DV8235"):
            raise ValueError("Проверьте параметры служб МТС для выбранной модели.")
        with self.lock:
            if self.restarting:
                raise ValueError("Мастер перезапускается для обновления.")
            if self.job.get("status") == "running":
                raise ValueError("Дождитесь завершения текущей настройки.")
            job_id = secrets.token_hex(12)
            self.job = dict(id=job_id, status="running", messages=[], setupPrompt=None, result=None, error=None)
            self.plan = {key: plan[key] for key in ("device", "serial", "model", "launcher", "apps",
                         "cleanup", "voice", "phone", "animations", "operatorTools", "scenario", "player") if key in plan}
        threading.Thread(target=self._apply, args=(plan,), daemon=False).start()
        return job_id

    def _apply(self, plan):
        def emit(message):
            with self.lock:
                self.job["messages"].append(str(message))

        def on_setup(message):
            with self.lock:
                self.job["setupPrompt"] = message

        try:
            result = self.toolkit.apply(plan, emit, on_setup=on_setup)
        except Exception as exc:
            with self.lock:
                self.job.update(status="error", setupPrompt=None, error=str(exc))
        else:
            with self.lock:
                self.job.update(status="done", setupPrompt=None, result=result)

    def active(self):
        with self.lock:
            return {"id": self.job["id"], "plan": self.plan} if self.job.get("status") == "running" else {}

    def snapshot(self):
        with self.lock:
            return {**self.job, "messages": list(self.job.get("messages", []))}


class LocalApp(ThreadingHTTPServer):
    def __init__(self, root, web, toolkit, discovery=None, updater=None):
        self.root, self.web, self.toolkit = root, web.resolve(), toolkit
        self.discovery, self.updater, self.close_window = discovery, updater, None
        self.catalog = json.loads((root / "assets/catalog.json").read_text(encoding="utf-8-sig"))
        self.runs = ActiveRun(toolkit, self.catalog)
        self.token = secrets.token_urlsafe(32)
        self.app = self
        self.phone = PhoneAccess(self, Handler)
        super().__init__(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.server_port}"

    def server_close(self):
        self.phone.stop()
        super().server_close()

    def service_actions(self):
        if self.updater:
            self.updater.check()


class Handler(BaseHTTPRequestHandler):
    @property
    def desktop(self):
        return self.server.app

    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                         "connect-src 'self'; object-src 'none'; frame-ancestors 'none'; "
                         "form-action 'none'; base-uri 'none'")
        super().end_headers()

    def _json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _allowed(self, api):
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin", self.server.origin)
        if (host != self.server.origin.removeprefix("http://") or origin != self.server.origin
                or (api and self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"))):
            self._json({"error": "Откройте мастер по адресу, который показан на ПК."}, 403)
            return False
        if self.server is self.desktop:
            token = self.headers.get("X-Toolkit-Token", "")
            if api and not hmac.compare_digest(token.encode(), self.desktop.token.encode()):
                self._json({"error": "Откройте мастер из программы на ПК."}, 403)
                return False
        elif self.server is not self.desktop.phone.listener:
            self._json({"error": "Сетевой доступ выключен на ПК."}, 403)
            return False
        return True

    def do_GET(self):
        path = unquote(urlsplit(self.path).path)
        protected = path.startswith("/api/") or (path == "/files/OEMClient.apk" and self.server is not self.desktop)
        if not self._allowed(protected):
            return
        if path == "/api/catalog":
            return self._json(self.desktop.catalog)
        if path == "/api/devices":
            try:
                devices = self.desktop.toolkit.devices()
                if self.desktop.discovery and not self.desktop.runs.active():
                    return self._json(self.desktop.discovery.snapshot(devices, urlsplit(self.path).query == "refresh=1"))
                return self._json({"devices": devices})
            except Exception as exc:
                return self._json({"error": str(exc)}, 503)
        if path == "/api/active-job":
            return self._json(self.desktop.runs.active())
        if path == "/api/update":
            if self.server is not self.desktop:
                return self._json({"error": "Обновление доступно в приложении на ПК."}, 403)
            if not self.desktop.updater:
                return self._json({"phase": "disabled"})
            return self._json(self.desktop.updater.snapshot())
        if path.startswith("/api/jobs/"):
            job = self.desktop.runs.snapshot()
            if job.get("id") != path.removeprefix("/api/jobs/"):
                return self._json({"error": "Сеанс настройки не найден."}, 404)
            return self._json(job)
        oem = path == "/files/OEMClient.apk"
        if oem:
            file = self.desktop.root / "assets/OEMClient.apk"
        else:
            parts = (path.removeprefix("/") or "index.html").split("/")
            if any(not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", part) for part in parts):
                return self._json({"error": "Файл не найден."}, 404)
            file = self.desktop.web.joinpath(*parts).resolve()
            if not file.is_relative_to(self.desktop.web):
                return self._json({"error": "Файл не найден."}, 404)
        if not file.is_file():
            return self._json({"error": "Файл не найден."}, 404)
        self.send_response(200)
        content_type = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        if file.suffix == ".js":
            content_type = "text/javascript; charset=utf-8"
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(file.stat().st_size))
        if oem:
            self.send_header("Content-Disposition", 'attachment; filename="OEMClient.apk"')
        self.end_headers()
        try:
            with file.open("rb") as source:
                shutil.copyfileobj(source, self.wfile)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_POST(self):
        path = urlsplit(self.path).path
        if not self._allowed(True):
            return
        if (path.startswith("/api/update/") or path in ("/api/phone/start", "/api/phone/stop")) and self.server is not self.desktop:
            return self._json({"error": "Проверьте, где открыт мастер подключения."}, 403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 16384 or self.headers.get_content_type() != "application/json":
                raise ValueError("Некорректный запрос.")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("Некорректный запрос.")
            if path in ("/api/update/check", "/api/update/restart"):
                updater = self.desktop.updater
                if not updater:
                    raise ValueError("Запустите собранный мастер для Windows.")
                if path == "/api/update/restart":
                    runs = self.desktop.runs
                    with runs.lock:
                        if runs.job.get("status") == "running":
                            raise ValueError("Дождитесь завершения настройки приставки.")
                        newer = installed(updater.cache)
                        if runs.restarting or updater.snapshot()["phase"] != "ready" or not newer:
                            raise ValueError("Нет готового обновления.")
                        launch_release(newer)
                        runs.restarting = True
                    self._json({"restarting": True})
                    self.desktop.close_window()
                    return
                updater.check(force=True)
                return self._json(updater.snapshot())
            if path == "/api/phone/start":
                return self._json(self.desktop.phone.start(data.get("address")))
            if path == "/api/phone/stop":
                self.desktop.phone.stop()
                return self._json({"stopped": True})
            if path == "/api/connect":
                address = data.get("address")
                if not isinstance(address, str) or len(address) > 255:
                    raise ValueError("Укажите локальный адрес приставки.")
                address = local_address(address)
                return self._json({"message": self.desktop.toolkit.connect(address), "address": address})
            if path == "/api/pair":
                return self._json({"message": self.desktop.toolkit.pair(data.get("address"), data.get("code"))})
            if path == "/api/launcher-state":
                return self._json(self.desktop.toolkit.launcher_state(data.get("device"), data.get("serial")))
            if path == "/api/apply":
                return self._json({"id": self.desktop.runs.start(data)}, 202)
            self._json({"error": "Команда не найдена."}, 404)
        except (ValueError, RuntimeError, OSError) as exc:
            self._json({"error": str(exc)}, 400)
        except Exception as exc:
            self._json({"error": str(exc)}, 500)


def persistent_adb(tools, cache):
    # The ADB server outlives the one-file executable's temporary directory.
    with (tools / "adb.exe").open("rb") as source:
        revision = hashlib.file_digest(source, "sha256").hexdigest()
    destination = cache / revision
    if not destination.is_dir():
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            staging = Path(tmp) / "tools"
            shutil.copytree(tools, staging)
            try:
                staging.rename(destination)
            except FileExistsError:
                if not destination.is_dir():
                    raise
    return destination / "adb.exe"


def main():
    import webview

    root = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    resources = Path(getattr(sys, "_MEIPASS", root))
    cache = Path(os.environ["LOCALAPPDATA"]) / "iptv-toolkit"
    portable_assets = Path(os.environ.get("IPTV_TOOLKIT_PORTABLE_ASSETS", root / "assets"))
    toolkit = Toolkit(resources, portable_assets)
    updater = None
    if getattr(sys, "frozen", False):
        updater = Updater(cache / "releases")
        newer = installed(updater.cache)
        if newer and newer != root:
            try:
                launch_release(newer)
                return
            except OSError:
                pass  # Keep the original portable app usable if Windows rejects the new executable.
        toolkit.adb = persistent_adb(resources / "tools", cache / "platform-tools")
    with LocalApp(resources, resources / "web", toolkit, LanDiscovery(), updater) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        webview.settings["ALLOW_DOWNLOADS"] = True
        window = webview.create_window("iptv-toolkit", f"{server.origin}/#token={server.token}",
                                       width=1200, height=800, min_size=(660, 540),
                                       background_color="#252720")

        def allow_close():
            if server.runs.snapshot().get("status") == "running":
                ctypes.windll.user32.MessageBoxW(0, "Дождитесь завершения настройки приставки.",
                                                "iptv-toolkit", 0x40)
                return False
            return True

        window.events.closing += allow_close
        server.close_window = window.destroy
        try:
            webview.start(gui="edgechromium")
        finally:
            server.shutdown()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        ctypes.windll.user32.MessageBoxW(0, str(error), "iptv-toolkit", 0x10)
        sys.exit(1)
