"""Configure the bundled Android clients through their public UI and backup format."""

import http.client
import json
import re
import secrets
import tempfile
import time
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from pathlib import Path


LAMPA = "top.rootu.lampa"
TORRSERVE = "ru.yourok.torrserve"
JUST = "com.brouken.player"
VIMU = ("net.gtvbox.videoplayer", "net.gtvbox.vimuhd", "net.gtvbox.vimu")
LOCAL_SERVER = "http://127.0.0.1:8090"
ETOR = "https://cub.red/plugin/etor"
JAC_RED = "https://jac.red"
VIEWING = {
    "torrserver_url": LOCAL_SERVER, "torrserver_use_link": "one",
    "torrserver_auth": "false", "internal_torrclient": "false",
    "parser_use": "true", "parser_torrent_type": "jackett", "jackett_interview": "all",
    "player": "android", "player_torrent": "android", "player_timecode": "continue",
    "playlist_next": "true", "torrserver_preload": "true",
}
BACKUP = ("Резервирование и восстановление", "Settings Backup & Restore")
EXPORT = ("Сделать резервную копию всех настроек", "Lampa & App Settings Backup")
RESTORE_APP = ("Восстановить настройки приложения", "Restore App Preferences")
RESTORE_WEB = ("Восстановить настройки Lampa", "Restore Lampa Settings")


def resolve_player(shell, choice, on_setup=None):
    candidates = VIMU if choice == "vimu" else (JUST,)
    def installed():
        for package in candidates:
            activity = shell("cmd", "package", "resolve-activity", "--brief", "--user", "0",
                             "-a", "android.intent.action.VIEW", "-d", LOCAL_SERVER + "/stream/test.mp4",
                             "-t", "video/*", "-p", package)
            if any(line.startswith(package + "/") for line in activity.splitlines()):
                return package

    player = installed()
    if player:
        return player
    if choice != "vimu":
        raise RuntimeError("Android не нашёл Just Player для открытия видео.")
    owner(shell)
    market = ("-a", "android.intent.action.VIEW", "-d", "market://details?id=" + VIMU[0], "-p", "com.android.vending")
    store = shell("cmd", "package", "resolve-activity", "--brief", "--user", "0", *market)
    if any(line.startswith("com.android.vending/") for line in store.splitlines()):
        reply = shell("am", "start", "-W", "--user", "0", *market, timeout=40)
        if "Status: ok" in reply.splitlines():
            if on_setup:
                on_setup("Установите ViMu Media Player в Google Play на ТВ. Покупку подтверждает владелец. "
                         "Мастер подождёт до пяти минут.")
            try:
                deadline = time.monotonic() + 300
                while time.monotonic() < deadline:
                    player = installed()
                    if player:
                        return player
                    time.sleep(2)
            finally:
                if on_setup:
                    on_setup(None)
    raise RuntimeError("Установите ViMu Media Player из магазина на приставке или выберите комплектный Just Player.")


def owner(shell):
    if shell("am", "get-current-user") != "0":
        raise RuntimeError("Вернитесь в профиль владельца приставки и повторите настройку.")


def launch(shell, component, *extras):
    owner(shell)
    reply = shell("am", "start", "-W", "--user", "0", "-n", component, *extras, timeout=40)
    if "Status: ok" not in reply.splitlines():
        raise RuntimeError("Android не подтвердил открытие приложения " + component.split("/")[0])


def screen(shell):
    output = shell("sh", "-c", """f=$(mktemp /data/local/tmp/iptv-screen.XXXXXX) || exit 1
        trap 'rm -f "$f"' EXIT
        uiautomator dump "$f" >/dev/null && cat "$f" """, timeout=20)
    start, end = output.find("<hierarchy"), output.rfind("</hierarchy>")
    if start >= 0 and end >= start:
        try:
            return list(ET.fromstring(output[start:end + 12]).iter("node"))
        except ET.ParseError:
            pass
    return []


def tap(shell, nodes, package, *, labels=(), resource=""):
    for node in nodes:
        if node.get("package") != package or node.get("enabled") != "true":
            continue
        if node.get("text") not in labels and not (resource and node.get("resource-id") == resource):
            continue
        bounds = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
        if bounds:
            left, top, right, bottom = map(int, bounds.groups())
            if left < right and top < bottom:
                owner(shell)
                shell("input", "tap", str((left + right) // 2), str((top + bottom) // 2))
                return True
    return False


def server_request(port, path, payload=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20 if path == "/settings" else 3)
    try:
        body = json.dumps(payload).encode() if payload is not None else None
        conn.request("POST" if body else "GET", path, body, {"Content-Type": "application/json"})
        reply = conn.getresponse()
        if reply.status in (401, 403):
            raise RuntimeError("Локальный TorrServer защищён паролем. Проверьте авторизацию в TorrServe.")
        if reply.status != 200:
            raise OSError("TorrServer HTTP " + str(reply.status))
        data = reply.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise RuntimeError("TorrServer вернул слишком большой ответ.")
        return data
    finally:
        conn.close()


def setup_server(run, transport, shell, emit, on_setup):
    port = run("-t", transport, "forward", "tcp:0", "tcp:8090")
    if not port.isdecimal() or not 1 <= int(port) <= 65535:
        raise RuntimeError("Не удалось открыть локальное подключение к TorrServer через ADB.")
    try:
        deadline = time.monotonic() + 150
        opened = installing = False
        while time.monotonic() < deadline:
            try:
                version = server_request(int(port), "/echo").decode("ascii").strip()
                if not re.fullmatch(r"(?i)(?:TorrServer\s+)?MatriX[.\s_-]+[\w.-]+", version):
                    raise RuntimeError("На порту 8090 отвечает другой сервер или неподдерживаемая версия TorrServer.")
                break
            except (OSError, http.client.HTTPException):
                if not opened:
                    launch(shell, TORRSERVE + "/.ui.activities.main.SettingsActivity")
                    opened = True
                    if on_setup:
                        on_setup("Если Android запросит доступ к файлам для TorrServe, подтвердите его на ТВ.")
                elif not installing:
                    installing = tap(shell, screen(shell), TORRSERVE, resource=TORRSERVE + ":id/btnUpdate")
                    if installing:
                        emit("TorrServe загружает сервер для процессора приставки")
                time.sleep(1)
        else:
            raise RuntimeError("TorrServer не ответил на 127.0.0.1:8090. В TorrServe выберите локальный сервер, "
                               "откройте «Обновление сервера» и проверьте доступ приставки к GitHub.")
        emit("Получен ответ локального сервера: " + version)
        owner(shell)
        settings = json.loads(server_request(int(port), "/settings", {"action": "get"}))
        if not isinstance(settings, dict) or type(settings.get("EnableRutorSearch")) is not bool:
            raise RuntimeError("Эта версия TorrServer не поддерживает встроенный поиск. Обновите сервер в TorrServe.")
        if not settings["EnableRutorSearch"]:
            settings["EnableRutorSearch"] = True
            try:
                server_request(int(port), "/settings", {"action": "set", "sets": settings})
            except (OSError, http.client.HTTPException):
                pass  # The server can restart its engine before acknowledging a saved setting.
            for _ in range(5):
                try:
                    saved = json.loads(server_request(int(port), "/settings", {"action": "get"}))
                    if saved.get("EnableRutorSearch") is True:
                        break
                except (OSError, http.client.HTTPException):
                    pass
                time.sleep(1)
            else:
                raise RuntimeError("TorrServer не сохранил настройку поиска.")
        return version
    finally:
        if on_setup:
            on_setup(None)
        run("-t", transport, "forward", "--remove", "tcp:" + port)


def backup_action(shell, labels, on_setup):
    deadline = time.monotonic() + 70
    requested = False
    while time.monotonic() < deadline:
        nodes = screen(shell)
        if tap(shell, nodes, LAMPA, labels=labels):
            if on_setup:
                on_setup(None)
            return
        if tap(shell, nodes, LAMPA, labels=BACKUP):
            requested = True
        elif any(n.get("resource-id") == LAMPA + ":id/etLampaUrl" for n in nodes):
            if any(n.get("resource-id") == LAMPA + ":id/etLampaUrl" and n.get("text") == "http://lampa.mx"
                   for n in nodes):
                tap(shell, nodes, LAMPA, resource="android:id/button1")
            requested = False
        elif not requested and any(n.get("package") == LAMPA for n in nodes):
            owner(shell)
            shell("input", "keyevent", "KEYCODE_MENU")
            requested = True
        elif on_setup:
            on_setup("Если на ТВ появился запрос Lampa, подтвердите разрешение или первый запуск. "
                     "Мастер ждёт меню резервирования Lampa.")
        time.sleep(0.5)
    raise RuntimeError("Не удалось открыть пункт «" + labels[0] + "» в Lampa. "
                       "Завершите первый запуск и проверьте язык приложения (русский или английский).")


@contextmanager
def backup_workspace(shell, base):
    # Keep the app's backup rotation away from the owner's original files, including on retry.
    prefix = 'set -e; cd "$1"; w=.iptv-toolkit-lampa; '
    session = secrets.token_hex(12)
    recover = """
        if [ -f "$w/owned" ]; then
            if [ -f LAMPA/.iptv-toolkit-session ]; then
                test ! -e "$w/used"
                mv LAMPA "$w/used"
            fi
            if [ -d "$w/original" ]; then test ! -e LAMPA; mv "$w/original" LAMPA; fi
            for d in "$w/new" "$w/used"; do
                if [ -d "$d" ]; then
                    test -f "$d/.iptv-toolkit-session"
                    rm -f "$d"/settings.backup* "$d"/storage.backup*
                    test "$(ls -A "$d")" = .iptv-toolkit-session
                    rm "$d/.iptv-toolkit-session"
                    rmdir "$d"
                fi
            done
            if [ -d "$w/recovering" ]; then rmdir "$w/recovering"; fi
            rm "$w/owned"; rmdir "$w"
        fi
    """
    setup = """
        mkdir "$w"; echo "$2" > "$w/owned"; mkdir "$w/new"; touch "$w/new/.iptv-toolkit-session"
        if [ -e LAMPA ]; then test -d LAMPA; mv LAMPA "$w/original"; fi
        mv "$w/new" LAMPA
    """
    shell("mkdir", "-p", base)
    # An interrupted import can be reclaimed after the longest possible menu/import sequence.
    claim = """
        if [ -e "$w" ]; then
            test -f "$w/owned" || exit 1
            age=$(( $(date +%s) - $(stat -c %Y "$w/owned") ))
            if [ "$age" -lt 600 ]; then echo busy; exit 0; fi
            mkdir "$w/recovering"
            """ + recover + """
        fi
    """
    try:
        if shell("sh", "-c", prefix + claim + setup, "sh", base, session) == "busy":
            raise RuntimeError("На приставке уже начата настройка Lampa. Если соединение оборвалось, "
                               "повторите через десять минут для возврата каталога резервных копий.")
        yield base + "/LAMPA"
    finally:
        try:
            shell("sh", "-c", prefix + 'test "$(cat "$w/owned" 2>/dev/null)" = "$2" || exit 0; ' + recover,
                  "sh", base, session)
        except RuntimeError as exc:
            raise RuntimeError("Восстановите ADB и повторите настройку Lampa для возврата каталога резервных копий "
                               + base + "/.iptv-toolkit-lampa.") from exc


def export_settings(shell, folder, on_setup):
    # Verification must observe new files, never the input to the preceding restore.
    shell("sh", "-c", 'test -f "$1/.iptv-toolkit-session" && rm -f "$1/settings.backup" "$1/storage.backup"',
          "sh", folder)
    backup_action(shell, EXPORT, on_setup)
    for _ in range(25):
        if shell("sh", "-c", 'test -s "$1/storage.backup" && echo ready || true', "sh", folder) == "ready":
            result = []
            for name in ("settings", "storage"):
                root = ET.fromstring(shell("cat", folder + "/" + name + ".backup"))
                if root.tag != "map":
                    raise RuntimeError("Lampa вернула неизвестный формат настроек.")
                result.append({n.get("name"): n.text or "" for n in root.findall("string")})
            return result
        time.sleep(0.6)
    raise RuntimeError("Lampa не сохранила настройки. Проверьте доступ к файлам и загрузку каталога на ТВ.")


def viewing_settings(current):
    try:
        plugins = json.loads(current.get("plugins", "[]"))
    except ValueError:
        raise RuntimeError("Не удалось прочитать список расширений Lampa. Проверьте его на ТВ.") from None
    if not isinstance(plugins, list) or not all(isinstance(p, (str, dict)) for p in plugins):
        raise RuntimeError("Неизвестный формат списка расширений Lampa. Список сохранён.")
    extensions = []
    found = False
    for plugin in plugins:
        url = plugin if isinstance(plugin, str) else plugin.get("url")
        if isinstance(url, str) and re.fullmatch(r"https?://cub\.(?:red|best|watch)/plugin/etor/?", url):
            if found:
                continue
            found = True
            plugin = {**(plugin if isinstance(plugin, dict) else {}), "url": ETOR, "status": 1}
        extensions.append(plugin)
    if not found:
        extensions.append({"url": ETOR, "name": "Etor", "status": 1})
    slots = ("", "_two")
    urls = {s: current.get("jackett_url" + s, "").rstrip("/") for s in slots}
    existing = next((s for s in slots if urls[s] in (JAC_RED, "jac.red", "http://jac.red")), None)
    if existing is None:
        slot = next((s for s in slots if not urls[s] and not current.get("jackett_key" + s)), "_two")
    else:
        slot = existing
    profile = {**VIEWING, "jackett_url" + slot: JAC_RED, "parser_use_link": "two" if slot else "one",
               "plugins": json.dumps(extensions, ensure_ascii=False, separators=(",", ":"))}
    if existing is None and current.get("jackett_key" + slot):
        # Android skips empty XML strings; Lampa decodes "false" to an empty API key for requests.
        profile["jackett_key" + slot] = "false"
    return profile


def apply_preferences(run, transport, shell, folder, name, values, action, on_setup):
    data = ET.Element("map")
    for key, value in values.items():
        ET.SubElement(data, "string", name=key).text = value
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / (name + ".backup")
        ET.ElementTree(data).write(file, encoding="utf-8", xml_declaration=True)
        run("-t", transport, "push", str(file), folder + "/" + file.name)
    backup_action(shell, action, on_setup)
    time.sleep(2)


def configure_lampa(run, transport, shell, player, emit, on_setup=None):
    emit("Запускаем и проверяем TorrServer на приставке")
    version = setup_server(run, transport, shell, emit, on_setup)
    emit("Открываем Lampa и считываем текущий профиль")
    launch(shell, LAMPA + "/.MainActivity")
    nodes = screen(shell)
    if any(n.get("resource-id") == LAMPA + ":id/etLampaUrl" and n.get("text") == "http://lampa.mx" for n in nodes):
        tap(shell, nodes, LAMPA, resource="android:id/button1")
        time.sleep(3)
    sdk = int(shell("getprop", "ro.build.version.sdk"))
    base = "/sdcard/Documents" if sdk >= 30 else "/sdcard"
    try:
        with backup_workspace(shell, base) as folder:
            native, storage = export_settings(shell, folder, on_setup)
            if not native.get("url") or not storage:
                raise RuntimeError("Откройте веб-каталог Lampa на телевизоре и повторите настройку.")
            profile = viewing_settings(storage)
            if native.get("player") != player:
                emit("Назначаем внешний плеер Lampa")
                apply_preferences(run, transport, shell, folder, "settings", {"player": player}, RESTORE_APP, on_setup)
            if any(storage.get(k) != v for k, v in profile.items()):
                emit("Настраиваем поиск Jackett через jac.red, TorrServer, плеер и расширение Etor")
                apply_preferences(run, transport, shell, folder, "storage", profile, RESTORE_WEB, on_setup)
            native, storage = export_settings(shell, folder, on_setup)
            if (native.get("player") != player
                    or any(storage.get(k) != v for k, v in profile.items() if k != "plugins")
                    or not any(isinstance(p, dict) and p.get("url") == ETOR and p.get("status") == 1
                               for p in json.loads(storage.get("plugins", "[]")))):
                raise RuntimeError("Повторное чтение настроек Lampa не подтвердило профиль. Откройте каталог и повторите.")
    finally:
        if on_setup:
            on_setup(None)
    emit("Lampa сохранила настройки Jackett (jac.red), TorrServer, расширения и плеера")
    return {"serverVersion": version, "playerPackage": player}
