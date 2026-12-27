"""Тесты серверного проводника: листинг, сортировка, поиск, last_path."""

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import HTTPException

from protocol import envconfig
from protocol import fsapi
from protocol import settings as S


def expect_http(fn, status: int):
    try:
        fn()
        raise AssertionError(f"ожидалась HTTPException {status}")
    except HTTPException as e:
        assert e.status_code == status, e.status_code


def test_list(tmp: Path) -> None:
    root = tmp / "root"
    (root / "b_dir" / "inner").mkdir(parents=True)
    (root / "a_dir").mkdir()
    (root / "z.txt").write_bytes(b"12345")
    (root / "a.bin").write_bytes(b"\x00" * 10)
    (root / "b_dir" / "inner" / "deep.py").write_text("print(1)", encoding="utf-8")

    res = fsapi.list_dir(str(root))
    assert Path(res["path"]) == root.resolve()
    assert res["parent"] == str(root.resolve().parent)
    assert res["roots"] and res["roots"][0]["path"]
    assert res["home"] == str(Path.home())
    names = [e["name"] for e in res["entries"]]
    assert names == ["a_dir", "b_dir", "a.bin", "z.txt"], names
    by = {e["name"]: e for e in res["entries"]}
    assert by["a_dir"]["is_dir"] is True and by["a_dir"]["size"] is None
    assert by["a_dir"]["ext"] == ""
    assert by["z.txt"]["is_dir"] is False and by["z.txt"]["size"] == 5
    assert by["z.txt"]["ext"] == ".txt"
    assert isinstance(by["z.txt"]["mtime"], float)
    print("ok: листинг папки, сортировка (папки → файлы по имени), метаданные")


def test_list_errors() -> None:
    root = Path(tempfile.mkdtemp(prefix="itv2_fs_err_"))
    try:
        f = root / "f.txt"
        f.write_text("x", encoding="utf-8")
        expect_http(lambda: fsapi.api_list(path=str(f), remember=0), 400)
        expect_http(lambda: fsapi.api_list(path=str(root / "missing"), remember=0), 404)
        # путь-файл -> не папка; пустой путь -> стартовый
        res = fsapi.api_list(path="", remember=0)
        assert Path(res["path"]).is_dir()
        print("ok: ошибки list (не папка / не найдено), пустой путь = старт")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_search(tmp: Path) -> None:
    root = tmp / "search"
    (root / "sub" / "deeper").mkdir(parents=True)
    (root / "alpha.txt").write_text("a", encoding="utf-8")
    (root / "Beta.TXT").write_text("b", encoding="utf-8")
    (root / "other.bin").write_bytes(b"\x01")
    (root / "sub" / "alpha_copy.txt").write_text("c", encoding="utf-8")
    (root / "sub" / "deeper" / "ALPHA_final.log").write_text("d", encoding="utf-8")

    nonrec = fsapi.search_dir(str(root), "alpha", recursive=False)
    names = [e["name"] for e in nonrec["entries"]]
    assert names == ["alpha.txt"], names
    assert nonrec["recursive"] is False and nonrec["truncated"] is False
    case = fsapi.search_dir(str(root), "beta", recursive=False)
    assert [e["name"] for e in case["entries"]] == ["Beta.TXT"]

    rec = fsapi.search_dir(str(root), "alpha", recursive=True)
    rels = [e["rel"].replace("\\", "/") for e in rec["entries"]]
    assert rels == ["alpha.txt", "sub/alpha_copy.txt", "sub/deeper/ALPHA_final.log"], rels
    assert all("path" in e for e in rec["entries"])
    assert rec["truncated"] is False

    empty = fsapi.search_dir(str(root), "   ", recursive=True)
    assert empty["entries"] == []
    none = fsapi.search_dir(str(root), "zzzzz", recursive=True)
    assert none["entries"] == []
    print("ok: поиск по имени (регистр не важен), в текущей папке и рекурсивно")


def test_search_limit(tmp: Path) -> None:
    root = tmp / "many"
    root.mkdir()
    for i in range(fsapi.SEARCH_LIMIT + 5):
        (root / f"match_{i:04d}.txt").write_text("", encoding="utf-8")
    res = fsapi.search_dir(str(root), "match", recursive=False)
    assert len(res["entries"]) == fsapi.SEARCH_LIMIT and res["truncated"] is True
    print("ok: лимит результатов поиска и флаг truncated")


def test_remember_last_path(tmp: Path) -> None:
    old_settings, old_env = S.SETTINGS_PATH, envconfig.ENV_PATH
    try:
        S.SETTINGS_PATH = tmp / "settings.yaml"
        envconfig.ENV_PATH = tmp / "missing.env"
        target = tmp / "remember_dir"
        target.mkdir()
        fsapi.api_list(path=str(target), remember=1)
        data = S.load_settings()
        assert Path(data["transmitter"]["last_path"]) == target.resolve(), data
        # путь из YAML используется как стартовый
        res = fsapi.api_list(path="", remember=0)
        assert Path(res["path"]) == target.resolve(), res["path"]
        # remember=0 не меняет last_path
        other = tmp / "other_dir"
        other.mkdir()
        fsapi.api_list(path=str(other), remember=0)
        assert Path(S.load_settings()["transmitter"]["last_path"]) == target.resolve()
        print("ok: last_path запоминается и используется как стартовый путь")
    finally:
        S.SETTINGS_PATH, envconfig.ENV_PATH = old_settings, old_env


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="itv2_fsapi_"))
    try:
        test_list(tmp)
        test_list_errors()
        test_search(tmp)
        test_search_limit(tmp)
        test_remember_last_path(tmp)
        print("ВСЕ ТЕСТЫ ПРОВОДНИКА ПРОЙДЕНЫ")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
