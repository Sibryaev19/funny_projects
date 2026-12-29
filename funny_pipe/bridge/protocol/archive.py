"""Упаковка zip с манифестом и безопасная распаковка.

Архив содержит выбранные файлы по относительным путям и внутренний манифест
`_funnypipe_manifest.json` (список файлов с размерами и sha256). Приёмник
проверяет sha256 всего архива (из заголовка передачи), затем распаковывает
в новую подпапку, сверяя каждый файл по манифесту; zip-slip исключён.
"""

import hashlib
import io
import json
import re
import shutil
import time
import zipfile
from pathlib import Path

MANIFEST_NAME = "_funnypipe_manifest.json"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_rel_path(rel: str) -> str:
    """Нормализует относительный путь и отклоняет опасные (zip-slip)."""
    if not isinstance(rel, str):
        raise ValueError("путь не строка")
    rel = rel.replace("\\", "/")
    if "\x00" in rel:
        raise ValueError("NUL в пути")
    if rel.startswith("/"):
        raise ValueError(f"абсолютный путь запрещён: {rel!r}")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if not parts:
        raise ValueError("пустой путь")
    for p in parts:
        if p == "..":
            raise ValueError(f"путь с '..' запрещён: {rel!r}")
        if ":" in p:
            raise ValueError(f"диск/поток в пути запрещён: {rel!r}")
    if re.match(r"^[A-Za-z]:", parts[0]):
        raise ValueError(f"абсолютный путь запрещён: {rel!r}")
    return "/".join(parts)


def _zipinfo(name: str) -> zipfile.ZipInfo:
    """Детерминированная запись без текущего времени — чтобы повторная сборка
    тех же файлов давала тот же zip/sha256 (нужно для докачки)."""
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


def build_zip(files) -> bytes:
    """files: [(rel_path, bytes)] -> zip_bytes (файлы + внутренний манифест)."""
    if not files:
        raise ValueError("нет файлов для передачи")
    manifest_files = []
    seen = set()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel, data in files:
            arc = safe_rel_path(rel)
            if arc == MANIFEST_NAME:
                raise ValueError(f"зарезервированное имя: {arc}")
            if arc in seen:
                raise ValueError(f"дублирующийся путь: {arc}")
            seen.add(arc)
            zf.writestr(_zipinfo(arc), data)
            manifest_files.append({"p": arc, "s": len(data), "h": sha256_bytes(data)})
        manifest = {"v": 1, "files": manifest_files}
        zf.writestr(_zipinfo(MANIFEST_NAME), json.dumps(manifest, ensure_ascii=False, separators=(",", ":")))
    return buf.getvalue()


def _unique_folder(dest_root: Path) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = dest_root / f"transfer_{stamp}"
    n = 1
    while folder.exists():
        folder = dest_root / f"transfer_{stamp}_{n}"
        n += 1
    folder.mkdir(parents=True)
    return folder


def extract_zip(zip_bytes: bytes, dest_root) -> Path:
    """Проверяет архив по манифесту и распаковывает в новую подпапку dest_root.

    Возвращает путь созданной папки; при любой ошибке папка удаляется и
    выбрасывается ValueError.
    """
    dest_root = Path(dest_root)
    dest_root.mkdir(parents=True, exist_ok=True)
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except Exception as e:
        raise ValueError(f"не zip-архив: {e}") from e

    with zf:
        names = set(zf.namelist())
        if MANIFEST_NAME not in names:
            raise ValueError("в архиве нет манифеста")
        try:
            manifest = json.loads(zf.read(MANIFEST_NAME).decode("utf-8"))
        except Exception as e:
            raise ValueError(f"битый манифест: {e}") from e
        entries = manifest.get("files") if isinstance(manifest, dict) else None
        if not isinstance(entries, list) or not entries:
            raise ValueError("пустой манифест")

        folder = _unique_folder(dest_root)
        try:
            for ent in entries:
                if not isinstance(ent, dict):
                    raise ValueError("битая запись манифеста")
                rel = safe_rel_path(ent.get("p"))
                if rel not in names:
                    raise ValueError(f"файла нет в архиве: {rel}")
                data = zf.read(rel)
                if len(data) != ent.get("s"):
                    raise ValueError(f"размер не совпал: {rel}")
                if sha256_bytes(data) != ent.get("h"):
                    raise ValueError(f"sha256 не совпал: {rel}")
                out = folder.joinpath(*rel.split("/"))
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return folder
