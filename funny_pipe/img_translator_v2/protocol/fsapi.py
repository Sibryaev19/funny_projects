"""Серверный проводник: листинг диска и поиск для web-интерфейсов.

Доступ только с localhost (оба сервиса слушают 127.0.0.1). Область — весь
диск: навигация по папкам, поиск по имени, метаданные файлов. Последний
открытый путь передатчика сохраняется в settings.yaml (transmitter.last_path).
"""

from __future__ import annotations

import ctypes
import os
import string
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from protocol import settings as S

router = APIRouter(prefix="/api/fs", tags=["fs"])

SEARCH_LIMIT = 500
SEARCH_SCAN_LIMIT = 50000
SKIP_DIR_NAMES = {
    "$recycle.bin", "system volume information", "recovery", "perflogs",
    "config.msi", "$winreagent", "windows", "programdata",
}


def list_roots() -> list[dict]:
    """Логические диски (Windows) или корень ФС."""
    roots: list[dict] = []
    if os.name == "nt":
        try:
            mask = ctypes.windll.kernel32.GetLogicalDrives()
            for i in range(26):
                if mask & (1 << i):
                    letter = string.ascii_uppercase[i]
                    roots.append({"name": f"{letter}:", "path": f"{letter}:\\"})
        except Exception:
            pass
        if not roots:
            for letter in string.ascii_uppercase:
                p = f"{letter}:\\"
                try:
                    if os.path.exists(p):
                        roots.append({"name": f"{letter}:", "path": p})
                except OSError:
                    pass
    if not roots:
        roots.append({"name": "/", "path": os.path.abspath(os.sep)})
    return roots


def _entry(full: Path, name: str, is_dir: bool, rel: str | None = None) -> dict:
    size = None
    mtime = None
    hidden = name.startswith(".")
    try:
        st = full.stat()
        if not is_dir:
            size = st.st_size
        mtime = st.st_mtime
        if os.name == "nt":
            attrs = getattr(st, "st_file_attributes", 0)
            # FILE_ATTRIBUTE_HIDDEN=0x2, FILE_ATTRIBUTE_SYSTEM=0x4
            hidden = hidden or bool(attrs & 0x2) or bool(attrs & 0x4)
    except OSError:
        pass
    data = {
        "name": name,
        "path": str(full),
        "is_dir": bool(is_dir),
        "size": size,
        "mtime": mtime,
        "ext": "" if is_dir else full.suffix.lower(),
        "hidden": bool(hidden),
    }
    if rel is not None:
        data["rel"] = rel
    return data


def resolve_default_folder(raw: str) -> Path | None:
    s = (raw or "").strip()
    if not s:
        return None
    p = Path(os.path.expanduser(s))
    if not p.is_absolute():
        p = S.PROJECT_ROOT / p
    try:
        if p.is_file():
            p = p.parent
        if p.is_dir():
            return p.resolve()
    except OSError:
        pass
    return None


def resolve_start_path() -> Path:
    """Стартовый путь проводника: last_path → default_folder → домашняя."""
    tx = S.load_settings()["transmitter"]
    last = (tx.get("last_path") or "").strip()
    if last:
        try:
            p = Path(os.path.expanduser(last))
            if p.is_dir():
                return p.resolve()
        except OSError:
            pass
    folder = resolve_default_folder(tx.get("default_folder") or "")
    if folder is not None:
        return folder
    home = Path.home()
    if home.is_dir():
        return home
    roots = list_roots()
    return Path(roots[0]["path"])


def _normalize_dir(path: str) -> Path:
    p = Path(os.path.expanduser(path))
    try:
        p = p.resolve()
    except OSError:
        p = Path(os.path.abspath(path))
    return p


def list_dir(path: str | None = None) -> dict:
    if not (path or "").strip():
        p = resolve_start_path()
    else:
        p = _normalize_dir(path)
        if not p.exists():
            raise FileNotFoundError(str(p))
        if p.is_file():
            raise NotADirectoryError(str(p))
        if not p.is_dir():
            raise NotADirectoryError(str(p))

    entries: list[dict] = []
    with os.scandir(p) as it:
        for de in it:
            try:
                is_dir = de.is_dir()
            except OSError:
                is_dir = False
            entries.append(_entry(Path(de.path), de.name, is_dir))
    entries.sort(key=lambda e: (not e["is_dir"], e["name"].casefold()))

    parent = None
    try:
        if p.parent != p:
            parent = str(p.parent)
    except OSError:
        parent = None

    return {
        "path": str(p),
        "parent": parent,
        "roots": list_roots(),
        "home": str(Path.home()),
        "entries": entries,
        "error": None,
    }


def _is_reparse(path: Path) -> bool:
    """Windows junction/symlink-каталог — не заходим при рекурсивном поиске."""
    try:
        st = path.stat()
    except OSError:
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & 0x400) or path.is_symlink()  # REPARSE_POINT


def search_dir(path: str | None, q: str, recursive: bool = False) -> dict:
    if not (path or "").strip():
        p = resolve_start_path()
    else:
        p = _normalize_dir(path)
        if not p.exists():
            raise FileNotFoundError(str(p))
        if not p.is_dir():
            raise NotADirectoryError(str(p))

    needle = (q or "").strip().casefold()
    result: list[dict] = []
    truncated = False

    if not needle:
        return {"path": str(p), "q": q or "", "recursive": bool(recursive),
                "entries": [], "truncated": False}

    if not recursive:
        try:
            with os.scandir(p) as it:
                for de in it:
                    if needle in de.name.casefold():
                        try:
                            is_dir = de.is_dir()
                        except OSError:
                            is_dir = False
                        result.append(_entry(Path(de.path), de.name, is_dir))
                        if len(result) >= SEARCH_LIMIT:
                            truncated = True
                            break
        except OSError:
            pass
        result.sort(key=lambda e: (not e["is_dir"], e["name"].casefold()))
        return {"path": str(p), "q": q or "", "recursive": False,
                "entries": result, "truncated": truncated}

    # Рекурсивный поиск: свой обход, чтобы не заходить в junction/reparse
    # и системные папки; лимиты на количество результатов и просмотренных узлов.
    scanned = 0
    stack: list[Path] = [p]
    while stack and not truncated:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                items = list(it)
        except OSError:
            continue
        for de in items:
            if truncated:
                break
            scanned += 1
            if scanned > SEARCH_SCAN_LIMIT:
                truncated = True
                break
            try:
                is_dir = de.is_dir()
            except OSError:
                is_dir = False
            if needle in de.name.casefold():
                try:
                    rel = os.path.relpath(de.path, p)
                except ValueError:
                    rel = de.name
                result.append(_entry(Path(de.path), de.name, is_dir, rel=rel))
                if len(result) >= SEARCH_LIMIT:
                    truncated = True
                    break
            if is_dir:
                if de.name.casefold() in SKIP_DIR_NAMES:
                    continue
                child = Path(de.path)
                if not _is_reparse(child):
                    stack.append(child)
    result.sort(key=lambda e: e.get("rel", e["name"]).casefold())
    return {"path": str(p), "q": q or "", "recursive": True,
            "entries": result, "truncated": truncated}


@router.get("/list")
def api_list(path: str = Query(""), remember: int = Query(0)) -> dict:
    try:
        res = list_dir(path or None)
    except FileNotFoundError:
        raise HTTPException(404, f"папка не найдена: {path}")
    except NotADirectoryError:
        raise HTTPException(400, f"это не папка: {path}")
    except PermissionError:
        raise HTTPException(403, f"нет доступа: {path}")
    except OSError as e:
        raise HTTPException(400, f"не удалось открыть папку: {e}")
    if remember and (path or "").strip():
        try:
            S.save_settings({"transmitter": {"last_path": res["path"]}})
        except Exception:
            pass
    return res


@router.get("/search")
def api_search(path: str = Query(""), q: str = Query(""),
               recursive: int = Query(0)) -> dict:
    try:
        return search_dir(path or None, q, bool(recursive))
    except FileNotFoundError:
        raise HTTPException(404, f"папка не найдена: {path}")
    except NotADirectoryError:
        raise HTTPException(400, f"это не папка: {path}")
    except PermissionError:
        raise HTTPException(403, f"нет доступа: {path}")
    except OSError as e:
        raise HTTPException(400, f"ошибка поиска: {e}")
