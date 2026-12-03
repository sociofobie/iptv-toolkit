"""Device discovery and model-specific setup for supported MTS Android TV boxes."""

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
PROJECTIVY = "com.spocky.projengmenu"
OKKO = "tv.okko.androidtv"
RUSTORE = "ru.vk.store.tv"
OEM_TOOLS = ("com.dcw.oemserviceclient", "ru.smart_itech.oem")
SETUP_EXTRAS = (
    "com.google.android.tv.setup.customizationsample", "com.ref.hookendchecker",
    "android.autoinstalls.config.sdmc",
)
COMMON_CLEANUP = SETUP_EXTRAS + (
    "com.google.android.youtube.tvmusic", "com.google.android.play.games",
    "com.sdmc.hwinfo", "com.google.android.apps.mediashell",
    "com.google.android.tvrecommendations", "com.android.printspooler",
    "com.google.android.syncadapters.calendar", "com.google.android.feedback",
)
CLEANUP = OEM_TOOLS + COMMON_CLEANUP + (
    "com.sdmc.leakbackcustomer", "com.sdmc.facTest", "com.android.bluetoothmidiservice",
)
PROFILES = {("DV9135", "DV9135-KRM"): CLEANUP,
            ("DV8235", "SDMC_DV8235"): COMMON_CLEANUP}
VOICE = "com.google.android.katniss"
PHONE = "com.google.android.tv.remote.service"
SCALES = ("window_animation_scale", "transition_animation_scale", "animator_duration_scale")
HOME_INTENT = ("-a", "android.intent.action.MAIN", "-c", "android.intent.category.HOME")
PKG = r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*"
COMPONENT = re.compile(rf"({PKG})/([A-Za-z_.][A-Za-z0-9_.$]*)", re.ASCII)
SETUP_TIMEOUT = 300
PERMISSION_UI = {"com.android.permissioncontroller", "com.google.android.permissioncontroller",
                 "com.android.packageinstaller", "com.google.android.packageinstaller"}


class DeviceError(RuntimeError):
    pass


class HomeIntercepted(DeviceError):
    pass


def full_component(value):
    pkg, _, activity = value.partition("/")
    if activity.startswith("."):
        activity = pkg + activity
    return f"{pkg}/{activity}"


def resumed_component(shell):
    dump = shell("dumpsys", "activity", "activities")
    for label in ("topResumedActivity", "mResumedActivity"):
        match = re.search(rf"\b{label}\s*[:=][^\n]*?\bu(\d+)\s+({COMPONENT.pattern})(?=[\s}}])", dump)
        if match:
            if match[1] != "0":
                raise DeviceError("Активный профиль Android изменился. Вернитесь в профиль владельца.")
            return full_component(match[2])
    return ""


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


def install_okko_from_store(shell, prepare_store, emit, on_setup):
    def listed(package, *flags):
        output = shell("pm", "list", "packages", *flags, "--user", "0", package)
        return f"package:{package}" in output.splitlines()

    def resolve(package, *intent):
        output = shell("cmd", "package", "resolve-activity", "--brief", "--user", "0", *intent, "-p", package)
        return any(COMPONENT.fullmatch(line) and line.startswith(package + "/") for line in output.splitlines())

    def okko_ready():
        return listed(OKKO, "-e") and resolve(OKKO, "-a", "android.intent.action.MAIN",
                                              "-c", "android.intent.category.LEANBACK_LAUNCHER")

    if listed(OKKO):
        if not listed(OKKO, "-e"):
            emit("Включаем установленный Okko")
            shell("pm", "enable", "--user", "0", OKKO)
        if not okko_ready():
            raise DeviceError("Okko уже установлен, но Android не подтвердил доступный экран приложения для ТВ.")
        emit("Okko уже установлен и доступен на телевизоре")
        return

    prepare_store()
    view = ("-a", "android.intent.action.VIEW", "-d", f"market://details?id={OKKO}")
    if not listed(RUSTORE, "-e") or not resolve(RUSTORE, *view):
        raise DeviceError("RuStore TV недоступен или не открывает карточки приложений. Обновите магазин на приставке и повторите установку Okko.")
    try:
        opened = shell("am", "start", "-W", "--user", "0", *view, "-p", RUSTORE, timeout=45)
    except DeviceError as exc:
        raise DeviceError(f"Не удалось открыть карточку Okko в RuStore TV. {exc}") from exc
    if "Status: ok" not in opened.splitlines():
        raise DeviceError("Не удалось открыть карточку Okko в RuStore TV. Откройте магазин на приставке и проверьте его первый запуск.")

    message = ("На телевизоре откройте карточку Okko в RuStore TV и нажмите «Установить». "
               "Если Android запросит разрешение на установку для RuStore TV, подтвердите его. Мастер продолжит автоматически.")
    emit(message)
    if on_setup:
        on_setup(message)
    deadline = time.monotonic() + SETUP_TIMEOUT
    try:
        while time.monotonic() < deadline:
            if shell("am", "get-current-user") != "0":
                raise DeviceError("Вернитесь в профиль владельца приставки и повторите установку Okko.")
            if okko_ready():
                emit("Установка Okko подтверждена. Приложение доступно на телевизоре")
                return
            time.sleep(2)
        raise DeviceError("За пять минут Android не подтвердил установку и доступность Okko на ТВ. "
                          "Проверьте интернет на приставке, завершите установку в RuStore TV и повторите запуск мастера.")
    finally:
        if on_setup:
            on_setup(None)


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
                              compatible=bool(serial and (model, product) in PROFILES),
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

    def _target(self, device, serial, expected_model=None):
        if not all(isinstance(value, str) and 0 < len(value) <= 255 for value in (device, serial)):
            raise DeviceError("Выберите приставку повторно.")
        state, meta = self._transports().get(device, ("", {}))
        transport = meta.get("transport_id", "")
        if state != "device" or not transport.isdigit():
            raise DeviceError("Приставка отключилась или ожидает подтверждения ADB.")
        model, product, hardware_serial = self._identity(transport)
        if ((model, product) not in PROFILES or hardware_serial != serial
                or (expected_model is not None and model != expected_model)):
            raise DeviceError("Устройство изменилось. Обновите список и выберите приставку повторно.")

        # A transport ID belongs to one ADB connection, even if another box later gets the same IP.
        def shell(*args, timeout=15):
            return self._run("-t", transport, "shell", *(shlex.quote(arg) for arg in args), timeout=timeout)

        if shell("am", "get-current-user") != "0":
            raise DeviceError("Переключите Android на профиль владельца.")
        return transport, shell, PROFILES[model, product]

    def launcher_state(self, device, serial):
        _, shell, _ = self._target(device, serial)
        _, current, removable = current_home(shell)
        installed = packages(shell)
        catalog = json.loads((self.assets / "catalog.json").read_text(encoding="utf-8-sig"))
        available = [row["package"] for row in catalog["launchers"] if row["package"] in installed]
        if PROJECTIVY in installed and resolved_home(shell, PROJECTIVY).startswith(PROJECTIVY + "/"):
            available.append(PROJECTIVY)
        return {"current": current, "removable": removable, "installed": available}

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

    def apply(self, plan: dict, emit, on_setup=None):
        if not self.lock.acquire(blocking=False):
            raise DeviceError("Настройка уже выполняется.")
        try:
            return self._apply(plan, emit, on_setup)
        finally:
            self.lock.release()

    def _apply(self, plan, emit, on_setup):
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
        launchers[PROJECTIVY] = {"package": PROJECTIVY, "name": "Projectivy Launcher"}
        if plan["launcher"] not in launchers or any(p not in apps for p in picks):
            raise DeviceError("Выбранного приложения нет в комплекте.")
        launcher = launchers[plan["launcher"]]
        store_okko = OKKO in picks and apps[OKKO].get("source") == "store"
        bundled = [p for p in picks if not (store_okko and p == OKKO)]
        selected = [apps[p] for p in bundled]
        if launcher["package"] != PROJECTIVY:
            selected.insert(0, launcher)
        if selected:
            emit("Проверяем файлы выбранных приложений")
        paths = {i["package"]: self._apk(i) for i in selected}

        model = plan.get("model", "DV9135")
        operator_tools = plan.get("operatorTools", False)
        if not isinstance(model, str) or type(operator_tools) is not bool or (operator_tools and model != "DV8235"):
            raise DeviceError("Проверьте модель и настройки служб МТС.")
        transport, shell, profile = self._target(plan["device"], plan["serial"], model)
        if model == "DV8235" and plan["cleanup"]:
            if (shell("settings", "get", "global", "device_provisioned") != "1"
                    or shell("settings", "--user", "0", "get", "secure", "user_setup_complete") != "1"):
                profile = tuple(p for p in profile if p not in SETUP_EXTRAS)
                emit("Первоначальная настройка Android TV ещё не завершена. Сохраняем её три пакета.")
        listing = shell("pm", "list", "packages", "--show-versioncode", "--user", "0")
        versions = {pkg: int(code) for pkg, code in re.findall(rf"^package:({PKG})\s+versionCode:(\d+)\s*$", listing, re.M)}
        if "android" not in versions:
            raise DeviceError("Диспетчер пакетов Android ещё не готов.")
        disabled = set(shell("pm", "list", "packages", "-d", "--user", "0").splitlines())
        if store_okko and OKKO not in versions and RUSTORE not in versions and RUSTORE not in paths:
            paths[RUSTORE] = self._apk(apps[RUSTORE])

        def numeric_version(value):
            if not isinstance(value, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", value):
                return ()
            parts = [int(part) for part in value.split(".")]
            while len(parts) > 1 and parts[-1] == 0:
                parts.pop()
            return tuple(parts)

        def install(item):
            pkg, name, code = item["package"], item["name"], item["versionCode"]
            needs_install = versions.get(pkg, -1) < code
            kept = f"{name} уже установлен"
            bundled_version = numeric_version(item.get("version"))
            if needs_install and pkg in versions and bundled_version:
                dump = shell("dumpsys", "package", pkg)
                # Only the active Packages section describes the running APK of an updated system app.
                active = ("\n" + dump).partition("\nPackages:\n")[2]
                active = re.split(r"^\S", active, maxsplit=1, flags=re.M)[0]
                package = ("\n" + active).partition(f"\n  Package [{pkg}]")[2].partition("\n  Package [")[0]
                reported = re.search(r"^[ \t]+versionName=([^\s]+)[ \t]*$", package, re.M)
                if reported and numeric_version(reported[1]) > bundled_version:
                    needs_install = False
                    kept = f"{name}: сохраняем установленную версию {reported[1]} (в комплекте {item['version']})"
            if needs_install:
                emit(f"Устанавливаем {name}")
                result = self._run("-t", transport, "install", "-r", "--user", "0", paths[pkg], timeout=240)
                if "Success" not in result.splitlines():
                    raise DeviceError(f"{name}: {result[-300:]}")
                check = shell("pm", "list", "packages", "--show-versioncode", "--user", "0", pkg)
                if f"package:{pkg} versionCode:{code}" not in check.splitlines():
                    raise DeviceError(f"Не удалось подтвердить установку {name}.")
            else:
                emit(kept)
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

        pkg = launcher["package"]
        previous_role, previous, removable = current_home(shell)
        if "previousLauncher" in plan and (plan["previousLauncher"] != previous
                                           or plan.get("previousRemovable") is not removable):
            raise DeviceError("Домашний экран изменился. Вернитесь к выбору лаунчера и проверьте замену.")
        remove_previous = removable and previous != pkg and plan.get("previousLauncher") == previous
        old_name = launchers.get(previous, {}).get("name", previous)
        if pkg == PROJECTIVY:
            if pkg not in versions or f"package:{pkg}" in disabled:
                raise DeviceError("Projectivy Launcher недоступен. Проверьте выбор домашнего экрана.")
            emit("Используем установленный Projectivy Launcher")
        else:
            install(launcher)
        component = resolved_home(shell, pkg)
        if not component.startswith(pkg + "/"):
            raise DeviceError(f"{launcher['name']} не объявляет доступный домашний экран для этого профиля.")
        homes = {full_component(component)}
        info = shell("cmd", "package", "resolve-activity", "--user", "0", *HOME_INTENT, "-p", pkg)
        target = re.search(r"\btargetActivity=([A-Za-z_.][A-Za-z0-9_.$]*)(?=\s|$)", info)
        if target and target[1] != "null":
            homes.add(full_component(pkg + "/" + target[1]))
        preserve_role = False

        def verify_owner():
            if shell("am", "get-current-user") != "0":
                raise DeviceError("Активный профиль Android изменился. Вернитесь в профиль владельца.")

        def wait_for_home(assigned=False):
            nonlocal preserve_role
            consecutive = unrelated = 0
            waiting = False
            deadline = time.monotonic() + SETUP_TIMEOUT
            try:
                while time.monotonic() < deadline:
                    front = resumed_component(shell)
                    if front in homes:
                        unrelated = 0
                        consecutive += 1
                        if consecutive >= 5:
                            verify_owner()
                            if waiting:
                                holder = current_home(shell)[0]
                                if (assigned or holder != previous_role) and not holder.startswith(pkg + "/"):
                                    preserve_role = True
                                    raise DeviceError("Пока шла настройка, домашний экран был изменён на ТВ. Проверьте выбор.")
                                emit(f"Главный экран {launcher['name']} открыт. Продолжаем настройку")
                            return True
                    else:
                        consecutive = 0
                        app, _, activity = front.partition("/")
                        permission = app in PERMISSION_UI and "permission" in activity.lower()
                        if waiting and app in {"com.android.settings", "com.android.tv.settings"}:
                            permission = any(page in activity.lower() for page in
                                             ("permission", "accessibility", "manageexternalstorage", "notificationaccess"))
                        if app == pkg or permission:
                            unrelated = 0
                            if not waiting:
                                message = (f"Завершите настройку {launcher['name']} на телевизоре и откройте его "
                                           "главный экран. Мастер продолжит автоматически.")
                                waiting = True
                                emit(message)
                                if on_setup:
                                    on_setup(message)
                        else:
                            unrelated += 1
                            if unrelated >= 10:
                                return False
                    time.sleep(1 if waiting and not consecutive and not unrelated else 0.25)
                raise DeviceError(f"За пять минут главный экран {launcher['name']} не открылся. "
                                  "Завершите настройку на телевизоре и повторите запуск мастера.")
            finally:
                if waiting and on_setup:
                    on_setup(None)

        emit(f"Проверяем домашний экран {launcher['name']}")
        launch = shell("am", "start", "-W", "--user", "0", *HOME_INTENT, "-n", component, timeout=45)
        if "Status: ok" not in launch.splitlines() or not wait_for_home():
            raise DeviceError(f"Откройте {launcher['name']} на приставке, завершите его первый запуск и повторите настройку.")
        kion_restore = None
        old_restore = None

        def check_home():
            verify_owner()
            shell("input", "keyevent", "KEYCODE_HOME")
            if not wait_for_home(assigned=True) or not resolved_home(shell).startswith(pkg + "/"):
                if pkg != PROJECTIVY and PROJECTIVY in versions and resumed_component(shell).startswith(PROJECTIVY + "/"):
                    services = shell("settings", "--user", "0", "get", "secure", "enabled_accessibility_services")
                    if any(service.startswith(PROJECTIVY + "/") for service in services.split(":")):
                        raise HomeIntercepted("После нажатия «Домой» открылся Projectivy Launcher. "
                                          "Чтобы переключиться на другой лаунчер, отключите службу Projectivy "
                                          "в специальных возможностях приставки и повторите настройку.")
                raise HomeIntercepted("Кнопка «Домой» не открывает выбранный лаунчер. Завершите его первый запуск на телевизоре. "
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
                if not preserve_role:
                    if previous_role and previous_role.split("/")[0] not in ("android", "com.android.tv.settings"):
                        set_home(previous_role)
                    else:
                        shell("cmd", "role", "remove-role-holder", "--user", "0", "android.app.role.HOME", pkg)
                    if shell("am", "get-current-user") == "0":
                        shell("input", "keyevent", "KEYCODE_HOME")
            except DeviceError as rollback_error:
                errors.append(str(rollback_error))
            if errors:
                raise DeviceError(f"Проверьте подключение и выбор домашнего экрана на ТВ. Восстановление HOME: {' / '.join(errors)}")
            emit("Сохранён домашний экран, выбранный на телевизоре" if preserve_role
                 else "Восстановлены прежние настройки домашнего экрана")

        def retire_kion():
            nonlocal kion_restore
            if KION in versions and f"package:{KION}" not in disabled:
                emit("Отключаем KION после проверки нового домашнего экрана")
                state_text = shell("dumpsys", "package", KION)
                original = re.search(r"User 0:[^\n]*\benabled=(\d+)", state_text)
                if not original or original[1] not in ("0", "1"):
                    raise DeviceError("Не удалось сохранить исходное состояние KION.")
                kion_restore = "enable" if original[1] == "1" else "default-state"
            disable(KION)

        try:
            set_home(component)
            kion_has_priority = resolved_home(shell).startswith(KION + "/")
            if kion_has_priority:
                retire_kion()
            try:
                check_home()
            except HomeIntercepted:
                verify_owner()
                if not remove_previous or not (resolved_home(shell).startswith(previous + "/")
                                               or resumed_component(shell).startswith(previous + "/")):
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
            if plan["cleanup"] and not kion_has_priority:
                retire_kion()
                if kion_restore:
                    check_home()
            targets = list(profile) if plan["cleanup"] else []
            if operator_tools:
                emit("Отключаем OEMClient и операторский ТВ-вход МТС")
                targets.extend(OEM_TOOLS)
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
            for package in bundled:
                install(apps[package])
            if store_okko:
                verify_owner()

                def prepare_store():
                    if RUSTORE in bundled:
                        return
                    if RUSTORE not in versions:
                        emit("Для установки Okko добавляем RuStore TV из комплекта")
                        if RUSTORE not in paths:
                            paths[RUSTORE] = self._apk(apps[RUSTORE])
                        install(apps[RUSTORE])
                    elif f"package:{RUSTORE}" in disabled:
                        emit("Включаем RuStore TV для установки Okko")
                        shell("pm", "enable", "--user", "0", RUSTORE)

                install_okko_from_store(shell, prepare_store, emit, on_setup)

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
                "newlyDisabled": len(newly_disabled) + int(bool(kion_restore)),
                "animations": plan["animations"], "removedLauncher": old_name if remove_previous else ""}
