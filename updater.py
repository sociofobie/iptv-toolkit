"""Install verified GitHub releases side by side for the current Windows user."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path, PureWindowsPath
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request


VERSION = "1.9.0"
REPOSITORY = "sociofobie/iptv-toolkit"
API = f"https://api.github.com/repos/{REPOSITORY}/releases"
ARCHIVE = "iptv-toolkit-windows-x64.zip"
EXE = "iptv-toolkit.exe"
RELEASES = f"https://github.com/{REPOSITORY}/releases"


def version(value):
    match = re.fullmatch(r"v?(\d{1,5})\.(\d{1,5})\.(\d{1,5})", value)
    return tuple(map(int, match.groups())) if match else ()


def installed(cache):
    for folder in sorted(cache.glob("v*"), key=lambda p: version(p.name), reverse=True):
        if version(folder.name) <= version(VERSION):
            break
        try:
            if (folder / EXE).is_file() and (folder / "VERSION").read_text(encoding="ascii").strip() == folder.name[1:]:
                return folder
        except (OSError, UnicodeError):
            continue
    return None


def launch_release(folder):
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    env.setdefault("IPTV_TOOLKIT_PORTABLE_ASSETS", str(Path(sys.executable).resolve().parent / "assets"))
    subprocess.Popen([str(folder / EXE)], cwd=folder, env=env)


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        host = target.hostname or ""
        if target.scheme != "https" or (host not in ("api.github.com", "github.com")
                                       and not host.endswith(".githubusercontent.com")):
            raise ValueError("GitHub вернул неизвестный адрес загрузки.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def github(url, accept):
    req = Request(url, headers={"Accept": accept, "User-Agent": "iptv-toolkit/" + VERSION})
    return build_opener(ReleaseRedirect()).open(req, timeout=30)


def stage_release(cache, tag, asset, source, progress):
    size, digest = asset["size"], asset.get("digest") or ""
    if not version(tag) or not isinstance(size, int) or not 0 < size <= 2 * 1024**3 or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("В выпуске отсутствует размер или контрольная сумма SHA-256.")
    cache.mkdir(parents=True, exist_ok=True)
    destination = cache / ("v" + tag.removeprefix("v"))
    with tempfile.TemporaryFile(dir=cache) as archive, tempfile.TemporaryDirectory(prefix="download-", dir=cache) as tmp:
        sha = hashlib.sha256()
        received = 0
        while chunk := source.read(1024**2):
            received += len(chunk)
            if received > size:
                raise ValueError("Размер загрузки отличается от указанного GitHub.")
            archive.write(chunk)
            sha.update(chunk)
            progress(100 * received // size)
        if received != size or sha.hexdigest() != digest[7:]:
            raise ValueError("Проверка SHA-256 не прошла. Повторите загрузку.")
        staging = Path(tmp) / "app"
        with zipfile.ZipFile(archive) as bundle:
            entries = bundle.infolist()
            if len(entries) > 4000 or sum(i.file_size for i in entries) > 3 * 1024**3:
                raise ValueError("Некорректный размер распакованного выпуска.")
            for entry in entries:
                path = PureWindowsPath(entry.filename)
                if (not path.parts or path.anchor or ".." in path.parts or
                    any(p.endswith((".", " ")) or PureWindowsPath(p).is_reserved() or ":" in p for p in path.parts)):
                    raise ValueError("Некорректный путь в архиве выпуска.")
                target = staging.joinpath(*path.parts)
                if entry.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.open(entry) as src, target.open("xb") as dst:
                        shutil.copyfileobj(src, dst, 1024**2)
        if (not all((staging / name).is_file() for name in (EXE, "tools/adb.exe", "assets/catalog.json", "VERSION"))
                or (staging / "VERSION").read_text(encoding="ascii").strip() != destination.name[1:]):
            raise ValueError("Состав или версия комплекта не совпадает с выпуском.")
        try:
            staging.rename(destination)
        except FileExistsError:
            if (not (destination / EXE).is_file()
                    or (destination / "VERSION").read_text(encoding="ascii").strip() != destination.name[1:]):
                raise
    return destination


class Updater:
    def __init__(self, cache):
        self.cache = cache
        self.lock = threading.Lock()
        self.last = float("-inf")
        self.state = dict(phase="idle", current=VERSION, message="")

    def snapshot(self):
        with self.lock:
            return dict(self.state)

    def check(self, force=False):
        with self.lock:
            phase = self.state["phase"]
            interval = 300 if phase == "error" else 21600
            if phase in ("checking", "downloading", "ready") or (not force and time.monotonic() - self.last < interval):
                return
            self.last = time.monotonic()
            self.state.update(phase="checking", message="Проверяем выпуски GitHub…")
        threading.Thread(target=self._check, daemon=True).start()

    def _set(self, phase, message):
        with self.lock:
            self.state.update(phase=phase, message=message)

    def _check(self):
        try:
            with github(API + "/latest", "application/vnd.github+json") as response:
                release = json.load(response)
            tag = release["tag_name"]
            if not version(tag) or release.get("draft") or release.get("prerelease"):
                raise ValueError("GitHub вернул неизвестный формат стабильного выпуска.")
            if version(tag) <= version(VERSION):
                self._set("current", "Установлена актуальная версия " + VERSION)
                return
            asset = next((a for a in release["assets"] if a["name"] == ARCHIVE and a["state"] == "uploaded"), None)
            if not asset or type(asset["id"]) is not int:
                raise ValueError("В новом выпуске пока нет архива для Windows.")
            def progress(percent):
                self._set("downloading", f"Обновление {tag} · {percent}%")
            progress(0)
            with github(f"{RELEASES}/download/{tag}/{ARCHIVE}", "application/octet-stream") as source:
                stage_release(self.cache, tag, asset, source, progress)
            self._set("ready", f"Версия {tag} готова к запуску.")
        except HTTPError as exc:
            if exc.code in (403, 429) and (exc.headers.get("X-RateLimit-Remaining") == "0" or exc.headers.get("Retry-After")):
                self._set("error", "GitHub временно ограничил запросы. Мастер повторит проверку.")
            else:
                self._set("error", f"GitHub вернул ошибку {exc.code}. Попробуйте позже.")
        except (ValueError, zipfile.BadZipFile) as exc:
            self._set("error", str(exc))
        except Exception:
            self._set("error", "Не удалось получить обновление. Проверьте интернет и свободное место на диске.")
