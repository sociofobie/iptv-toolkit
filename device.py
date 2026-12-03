"""Device discovery and the DV9135 setup workflow. Only bundled, named actions are exposed."""

import hashlib
import ipaddress
import json
import re
import shlex
import subprocess
import threading
import time
from pathlib import Path


KION = "ru.mts.mtstv"
CLEANUP = (
    "com.dcw.oemserviceclient", "ru.smart_itech.oem",
    "com.google.android.tv.setup.customizationsample", "com.ref.hookendchecker",
    "android.autoinstalls.config.sdmc", "com.sdmc.leakbackcustomer",
    "com.google.android.youtube.tvmusic", "com.google.android.play.games",
    "com.sdmc.facTest", "com.sdmc.hwinfo", "com.google.android.apps.mediashell",
    "com.google.android.tvrecommendations", "com.android.printspooler",
    "com.google.android.syncadapters.calendar", "com.google.android.feedback",
    "com.android.bluetoothmidiservice",
)
VOICE = "com.google.android.katniss"
PHONE = "com.google.android.tv.remote.service"
SCALES = ("window_animation_scale", "transition_animation_scale", "animator_duration_scale")
HOME_INTENT = ("-a", "android.intent.action.MAIN", "-c", "android.intent.category.HOME")
PKG = r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*"
COMPONENT = re.compile(rf"({PKG})/([A-Za-z_.][A-Za-z0-9_.$]*)", re.ASCII)


class DeviceError(RuntimeError):
    pass


def resolved_home(shell, package=None):
    restrict = ("-p", package) if package else ()
    output = shell("cmd", "package", "resolve-activity", "--brief", "--user", "0", *HOME_INTENT, *restrict)
    return next((line for line in output.splitlines() if COMPONENT.fullmatch(line)), "")


def packages(shell, *flags):
    output = shell("pm", "list", "packages", *flags, "--user", "0")
    result = set(re.findall(rf"^package:({PKG})$", output, re.M))
    if not flags and "android" not in result:
        raise DeviceError("Android не подтвердил список установленных приложений.")
    return result


def current_home(shell):
    resolved = resolved_home(shell)
    roles = shell("dumpsys", "role")
    owner = re.search(r"\buser_id=0\b(.*?)(?:\buser_id=\d+\b|\Z)", roles, re.S)
    holder = re.search(r"name=android\.app\.role\.HOME\s+holders=(" + PKG + r")(?=\s|$)", owner[1]) if owner else None
    preferred = resolved_home(shell, holder[1]) if holder else ""
    if holder and not preferred.startswith(holder[1] + "/"):
        preferred = ""
    component = preferred or resolved
    package = component.partition("/")[0]
    handler = resolved.partition("/")[0]
    # Firmware can resolve KION even when Android has assigned HOME to the user's launcher.
    if package in {"android", "com.android.tv.settings", "com.android.settings"} or (
        preferred and handler not in {"", package, KION, "android"}
    ):
        package = ""
    removable = bool(package and package != KION and package in packages(shell, "-3"))
    return component, package, removable


def local_address(value):
    """Canonical numeric LAN endpoint, also accepting IPv4 without the default port."""
    if not isinstance(value, str):
        raise DeviceError("Укажите локальный IP-адрес приставки.")
    address = value.strip()
    ipv6 = re.fullmatch(r"\[([a-fA-F0-9:]+)\](?::([0-9]+))?", address)
    if ipv6:
        host, port = ipv6.groups()
    else:
        host, _, port = address.partition(":")
    try:
        ip = ipaddress.ip_address(host)
        if port and not re.fullmatch(r"[0-9]{1,5}", port):
            raise ValueError
        number = int(port or "5555")
        allowed = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
                   "fc00::/7", "fe80::/10")
        if not 1 <= number <= 65535 or not any(ip in ipaddress.ip_network(net) for net in allowed):
            raise ValueError
    except ValueError:
        raise DeviceError("Проверьте локальный IP-адрес и порт приставки, например 192.168.1.24:5555.") from None
    return f"[{ip}]:{number}" if ip.version == 6 else f"{ip}:{number}"


class Toolkit:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.adb = self.root / "tools" / "adb.exe"
        self.assets = self.root / "assets"
        self.lock = threading.Lock()

    def _run(self, *args, timeout=15):
        try:
            proc = subprocess.run(
                [str(self.adb), *args], capture_output=True, timeout=timeout,
                encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            raise DeviceError("ADB не успел завершить команду. Проверьте подключение и повторите настройку.") from None
        except OSError as exc:
            raise DeviceError(f"ADB недоступен. Распакуйте полный комплект с папкой tools. {exc.strerror}") from None
        if proc.returncode:
            detail = (proc.stderr.strip() or proc.stdout.strip()).splitlines()
            raise DeviceError(detail[-1][:350] if detail else "ADB вернул ошибку.")
        return proc.stdout.strip()

    def _transports(self):
        result = {}
        for line in self._run("devices", "-l").splitlines():
            fields = line.split()
            if len(fields) < 2 or fields[1] not in ("device", "offline", "unauthorized", "recovery", "sideload"):
                continue
            metadata = dict(f.split(":", 1) for f in fields[2:] if ":" in f)
            result[fields[0]] = (fields[1], metadata)
        return result

    def _identity(self, transport):
        def prop(key):
            return self._run("-t", transport, "shell", "getprop", key, timeout=5)

        return prop("ro.product.model"), prop("ro.product.device"), prop("ro.serialno")

    def devices(self):
        transports = self._transports()
        items = []
        for key, (state, meta) in transports.items():
            model, product, serial = meta.get("model", ""), "", ""
            if state == "device" and meta.get("transport_id", "").isdigit():
                try:
                    model, product, serial = self._identity(meta["transport_id"])
                except DeviceError:
                    state = "offline"
            items.append(dict(id=key, model=model, serial=serial, state=state,
                              compatible=bool(serial and model == "DV9135" and product == "DV9135-KRM"),
                              connection="network" if ":" in key or "._tcp" in key else "usb"))
        try:
            services = self._run("mdns", "services", timeout=5)
        except DeviceError:
            return items
        seen = set(transports)
        for line in services.splitlines():
            fields = line.split()
            if len(fields) != 3 or fields[1].rstrip(".") not in ("_adb._tcp", "_adb-tls-connect._tcp"):
                continue
            try:
                address = local_address(fields[2])
            except DeviceError:
                continue
            if address in seen:
                continue
            seen.add(address)
            hint = fields[0].removeprefix("adb-")
            items.append(dict(id=address, model="", serial="", advertisedSerial=hint,
                              state="discovered", compatible=False, connection="network"))
        return items

    def connect(self, address: str):
        address = local_address(address)
        message = self._run("connect", address, timeout=12)
        if "authenticate" in message.lower() or "unauthorized" in message.lower():
            return "Подтвердите доступ этого компьютера на телевизоре и обновите список."
        if not message.startswith(("already connected to ", "connected to ")):
            raise DeviceError(f"Подключение не удалось. {message[:240]}")
        return f"ADB подключился к {address}."

    def _target(self, device, serial):
        if not all(isinstance(value, str) and 0 < len(value) <= 255 for value in (device, serial)):
            raise DeviceError("Выберите приставку повторно.")
        state, meta = self._transports().get(device, ("", {}))
        transport = meta.get("transport_id", "")
        if state != "device" or not transport.isdigit():
            raise DeviceError("Приставка отключилась или ожидает подтверждения ADB.")
        if self._identity(transport) != ("DV9135", "DV9135-KRM", serial):
            raise DeviceError("Устройство изменилось. Обновите список и выберите приставку повторно.")

        # A transport ID belongs to one ADB connection, even if another box later gets the same IP.
        def shell(*args, timeout=15):
            return self._run("-t", transport, "shell", *(shlex.quote(arg) for arg in args), timeout=timeout)

        if shell("am", "get-current-user") != "0":
            raise DeviceError("Переключите Android на профиль владельца.")
        return transport, shell

    def launcher_state(self, device, serial):
        _, shell = self._target(device, serial)
        _, current, removable = current_home(shell)
        installed = packages(shell)
        catalog = json.loads((self.assets / "catalog.json").read_text(encoding="utf-8-sig"))
        return {"current": current, "removable": removable,
                "installed": [row["package"] for row in catalog["launchers"] if row["package"] in installed]}

    def _apk(self, item):
        package = item["package"]
        if not re.fullmatch(PKG, package) or not isinstance(item["versionCode"], int):
            raise DeviceError("В комплекте повреждён каталог приложений.")
        path = (self.assets / item["file"]).resolve()
        if not path.is_relative_to(self.assets) or not path.is_file():
            raise DeviceError(f"Файл {item['name']} отсутствует. Распакуйте комплект полностью.")
        digest = hashlib.sha256()
        with path.open("rb") as file:
            for block in iter(lambda: file.read(1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != item["sha256"].lower():
            raise DeviceError(f"Контрольная сумма {item['name']} не совпала. Распакуйте исходный комплект.")
        return str(path)

    def apply(self, plan: dict, emit):
        if not self.lock.acquire(blocking=False):
            raise DeviceError("Настройка уже выполняется.")
        try:
            return self._apply(plan, emit)
        finally:
            self.lock.release()

    def _apply(self, plan, emit):
        if not isinstance(plan, dict) or any(type(plan.get(k)) is not bool for k in ("cleanup", "voice", "phone", "animations")):
            raise DeviceError("Проверьте выбранные настройки.")
        if any(not isinstance(plan.get(k), str) or not plan[k] for k in ("device", "serial", "launcher")):
            raise DeviceError("Выберите приставку и домашний экран.")
        picks = plan.get("apps")
        if not isinstance(picks, list) or not all(isinstance(p, str) for p in picks) or len(set(picks)) != len(picks):
            raise DeviceError("Проверьте список приложений.")
        catalog = json.loads((self.assets / "catalog.json").read_text(encoding="utf-8-sig"))
        apps = {a["package"]: a for a in catalog["apps"]}
        launchers = {a["package"]: a for a in catalog["launchers"]}
        if plan["launcher"] not in launchers or any(p not in apps for p in picks):
            raise DeviceError("Выбранного приложения нет в комплекте.")
        launcher = launchers[plan["launcher"]]
        selected = [launcher, *(apps[p] for p in picks)]
        emit("Проверяем файлы выбранных приложений")
        paths = {i["package"]: self._apk(i) for i in selected}

        transport, shell = self._target(plan["device"], plan["serial"])
        listing = shell("pm", "list", "packages", "--show-versioncode", "--user", "0")
        versions = {pkg: int(code) for pkg, code in re.findall(rf"^package:({PKG})\s+versionCode:(\d+)\s*$", listing, re.M)}
        if "android" not in versions:
            raise DeviceError("Диспетчер пакетов Android ещё не готов.")
        disabled = set(shell("pm", "list", "packages", "-d", "--user", "0").splitlines())

        def install(item):
            pkg, name, code = item["package"], item["name"], item["versionCode"]
            if versions.get(pkg, -1) < code:
                emit(f"Устанавливаем {name}")
                result = self._run("-t", transport, "install", "-r", "--user", "0", paths[pkg], timeout=240)
                if "Success" not in result.splitlines():
                    raise DeviceError(f"{name}: {result[-300:]}")
                check = shell("pm", "list", "packages", "--show-versioncode", "--user", "0", pkg)
                if f"package:{pkg} versionCode:{code}" not in check.splitlines():
                    raise DeviceError(f"Не удалось подтвердить установку {name}.")
            else:
                emit(f"{name} уже установлен")
            if f"package:{pkg}" in disabled:
                shell("pm", "enable", "--user", "0", pkg)
                if f"package:{pkg}" not in shell("pm", "list", "packages", "-e", "--user", "0", pkg).splitlines():
                    raise DeviceError(f"Не удалось включить {name}.")

        count = 0
        newly_disabled = []

        def disable(pkg):
            nonlocal count
            if pkg not in versions:
                return
            if f"package:{pkg}" not in disabled:
                result = shell("pm", "disable-user", "--user", "0", pkg)
                if "new state: disabled-user" not in result:
                    raise DeviceError(f"Android не подтвердил отключение {pkg}.")
                disabled.add(f"package:{pkg}")
                if pkg != KION:
                    newly_disabled.append(pkg)
            count += 1

        def set_home(component):
            result = shell("cmd", "package", "set-home-activity", "--user", "0", component)
            if "Success" not in result.splitlines():
                raise DeviceError("Android отклонил назначение домашнего экрана.")

        def foreground(pkg, stable=False):
            consecutive = 0
            for attempt in range(10):
                out = shell("dumpsys", "activity", "activities")
                if re.search(rf"(?:mResumedActivity|topResumedActivity):[^\n]*\bu0\s+{re.escape(pkg)}/", out):
                    consecutive += 1
                    if consecutive >= (5 if stable else 1):
                        return True
                else:
                    consecutive = 0
                if attempt < 9:
                    time.sleep(0.25)
            return False

        pkg = launcher["package"]
        previous_role, previous, removable = current_home(shell)
        if "previousLauncher" in plan and (plan["previousLauncher"] != previous
                                           or plan.get("previousRemovable") is not removable):
            raise DeviceError("Домашний экран изменился. Вернитесь к выбору лаунчера и проверьте замену.")
        remove_previous = removable and previous != pkg and plan.get("previousLauncher") == previous
        old_name = launchers.get(previous, {}).get("name", previous)
        install(launcher)
        component = resolved_home(shell, pkg)
        if not component.startswith(pkg + "/"):
            raise DeviceError(f"{launcher['name']} не объявляет доступный домашний экран для этого профиля.")
        emit(f"Проверяем домашний экран {launcher['name']}")
        launch = shell("am", "start", "-W", "--user", "0", *HOME_INTENT, "-n", component, timeout=45)
        if "Status: ok" not in launch.splitlines() or not foreground(pkg):
            raise DeviceError(f"Откройте {launcher['name']} на приставке, завершите его первый запуск и повторите настройку.")
        kion_restore = None
        old_restore = None

        def check_home():
            shell("input", "keyevent", "KEYCODE_HOME")
            if not resolved_home(shell).startswith(pkg + "/") or not foreground(pkg, stable=True):
                raise DeviceError("Кнопка «Домой» не открывает выбранный лаунчер. Завершите его первый запуск на телевизоре. "
                                  "Если другой лаунчер перехватывает кнопку, отключите его службу в специальных возможностях.")

        def restore_home():
            errors = []
            # The original operator home can depend on services disabled later in this run.
            for other in reversed(newly_disabled):
                try:
                    shell("pm", "default-state", "--user", "0", other)
                    if f"package:{other}" not in shell("pm", "list", "packages", "-e", "--user", "0", other).splitlines():
                        shell("pm", "enable", "--user", "0", other)
                except DeviceError as rollback_error:
                    errors.append(str(rollback_error))
            for package, action in ((KION, kion_restore), (previous, old_restore)):
                if not action:
                    continue
                try:
                    shell("pm", action, "--user", "0", package)
                    if f"package:{package}" not in shell("pm", "list", "packages", "-e", "--user", "0", package).splitlines():
                        raise DeviceError(f"Android не включил {package}.")
                except DeviceError as rollback_error:
                    errors.append(str(rollback_error))
            try:
                if previous_role and previous_role.split("/")[0] not in ("android", "com.android.tv.settings"):
                    set_home(previous_role)
                else:
                    shell("cmd", "role", "remove-role-holder", "--user", "0", "android.app.role.HOME", pkg)
                shell("input", "keyevent", "KEYCODE_HOME")
            except DeviceError as rollback_error:
                errors.append(str(rollback_error))
            if errors:
                raise DeviceError(f"Проверьте подключение и выбор домашнего экрана на ТВ. Восстановление HOME: {' / '.join(errors)}")
            emit("Восстановлены прежние настройки домашнего экрана")

        try:
            set_home(component)
            resolved = resolved_home(shell)
            if plan["cleanup"] or resolved.startswith(KION + "/"):
                if KION in versions and f"package:{KION}" not in disabled:
                    emit("Отключаем KION после проверки нового домашнего экрана")
                    state_text = shell("dumpsys", "package", KION)
                    original = re.search(r"User 0:[^\n]*\benabled=(\d+)", state_text)
                    if not original or original[1] not in ("0", "1"):
                        raise DeviceError("Не удалось сохранить исходное состояние KION.")
                    kion_restore = "enable" if original[1] == "1" else "default-state"
                disable(KION)
            try:
                check_home()
            except DeviceError:
                if not remove_previous or not (resolved_home(shell).startswith(previous + "/") or foreground(previous)):
                    raise
                emit(f"{old_name} перехватывает «Домой». Временно отключаем его и проверяем снова")
                state_text = shell("dumpsys", "package", previous)
                enabled = re.search(r"User 0:[^\n]*\benabled=([01])\b", state_text)
                if not enabled:
                    raise DeviceError(f"Не удалось сохранить состояние {old_name}.")
                old_restore = "enable" if enabled[1] == "1" else "default-state"
                shell("pm", "disable-user", "--user", "0", previous)
                set_home(component)
                check_home()
            targets = list(CLEANUP) if plan["cleanup"] else []
            if plan["voice"]:
                targets.append(VOICE)
            if plan["phone"]:
                targets.append(PHONE)
            if targets:
                emit("Отключаем выбранные фоновые службы")
            for target in targets:
                disable(target)
            if plan["animations"]:
                emit("Сокращаем длительность анимаций до 0,25×")
                for key in SCALES:
                    shell("settings", "put", "global", key, "0.25")
                    if shell("settings", "get", "global", key) != "0.25":
                        raise DeviceError(f"Не удалось проверить настройку {key}.")
            for item in selected[1:]:
                install(item)

            expected = {p for p in targets if p in versions}
            if kion_restore or (plan["cleanup"] and KION in versions):
                expected.add(KION)
            actual = set(shell("pm", "list", "packages", "-d", "--user", "0").splitlines())
            if any(f"package:{p}" not in actual for p in expected):
                raise DeviceError("Android изменил состояние одного из отключённых пакетов. Повторите настройку.")
            if picks or remove_previous:
                check_home()
            if remove_previous:
                if shell("am", "get-current-user") != "0" or current_home(shell)[1] != pkg:
                    raise DeviceError("Android изменил профиль или назначение «Домой». Замена прервана.")
                if previous not in packages(shell, "-3"):
                    raise DeviceError(f"Android не подтвердил, что {old_name} можно удалить.")
        except DeviceError:
            restore_home()
            raise

        if remove_previous:
            emit(f"Удаляем прежний лаунчер {old_name} из профиля владельца с сохранением данных")
            try:
                reply = shell("pm", "uninstall", "-k", "--user", "0", previous, timeout=90)
            except DeviceError as exc:
                reply = str(exc)
            # A timeout can follow a successful uninstall. Only restore a confirmed installed HOME.
            try:
                remaining = packages(shell)
            except DeviceError as exc:
                raise DeviceError(f"Не удалось проверить удаление {old_name}. Восстановите подключение и проверьте лаунчеры.") from exc
            if previous in remaining:
                restore_home()
                raise DeviceError(f"Прежний лаунчер {old_name} остался установлен. Android: {reply[:220]}")
            emit(f"Прежний лаунчер удалён: {old_name}")
            try:
                check_home()
            except DeviceError as exc:
                raise DeviceError(f"{old_name} удалён. Не удалось повторно подтвердить «Домой»: {exc}") from exc
        emit("Проверка завершена")
        return {"launcher": launcher["name"], "apps": len(picks), "disabled": count,
                "animations": plan["animations"], "removedLauncher": old_name if remove_previous else ""}
