"""Use a supplied offline APK or download one verified file for the active job."""

import hashlib
import re
from pathlib import Path
from urllib.error import HTTPError, URLError

from updater import RELEASES, github


APK_RELEASE = "v1.9.0"


def resolve_apk(part, portable_assets, temporary, emit):
    relative, digest, size = part["file"], part["sha256"], part.get("size")
    if (not re.fullmatch(r"apks/[A-Za-z0-9._-]+\.apk", relative)
            or not re.fullmatch(r"[a-f0-9]{64}", digest) or type(size) is not int or size <= 0):
        raise ValueError("Некорректная запись APK в каталоге.")
    name = Path(relative).name
    local = portable_assets / relative
    if local.is_file() and local.stat().st_size == size:
        with local.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() == digest:
                return local
    emit(f"Скачиваем {name} ({size / 1024**2:.1f} МБ)")
    target = temporary / name
    try:
        with github(f"{RELEASES}/download/{APK_RELEASE}/{name}", "application/octet-stream") as source, target.open("xb") as file:
            total = 0
            sha = hashlib.sha256()
            while chunk := source.read(1024**2):
                total += len(chunk)
                if total > size:
                    raise ValueError(f"Размер {name} не совпадает с каталогом.")
                file.write(chunk)
                sha.update(chunk)
        if total != size or sha.hexdigest() != digest:
            raise ValueError(f"Проверка SHA-256 для {name} не прошла. Повторите установку.")
    except HTTPError as exc:
        raise ValueError(f"Не удалось скачать {name}. GitHub вернул ошибку {exc.code}.") from None
    except URLError:
        raise ValueError(f"Не удалось скачать {name}. Проверьте подключение к интернету и повторите установку.") from None
    return target
