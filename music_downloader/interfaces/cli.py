"""CLI: headless-запуск по task.env и служебные команды."""

from __future__ import annotations

import sys

from core.config import load_config, load_task_file
from core.engine import run_task
from core.library import manifest_path, scan_library
from sources.registry import get_source

USAGE = """Использование:
  python main.py web                 — запустить веб-приложение (127.0.0.1:8000)
  python main.py run [task.env]      — выполнить задание из task.env
  python main.py auth vk             — интерактивный вход в VK (токен в .env)
  python main.py scan                — перестроить manifest.json по папке музыки
"""


def cmd_run(task_file: str | None = None) -> int:
    task, overrides = load_task_file(task_file)
    source_name = task.get("SOURCE", "").strip()
    action = task.get("ACTION", "").strip()
    input_value = task.get("INPUT", "")
    if not source_name or not action:
        print("В task.env должны быть указаны SOURCE и ACTION (см. task.env.example)")
        return 2
    config = load_config(overrides)
    values = {"input": input_value, "filename": task.get("FILENAME", "")}
    try:
        summary = run_task(source_name, action, values, config, log=print)
    except KeyboardInterrupt:
        print("\nПрервано. Уже скачанное сохранено, повторный запуск докачает остальное.")
        return 130
    except Exception as exc:
        print(f"Ошибка: {exc}")
        return 1
    return 0 if not summary.get("failed") else 1


def cmd_web() -> int:
    import uvicorn

    from interfaces.web.app import app

    config = load_config()
    host = config.get("WEB_HOST", "127.0.0.1")
    port = config.get_int("WEB_PORT", 8000)
    print(f"Веб-приложение: http://{host}:{port}")
    uvicorn.run(app, host=host, port=port, log_level="info")
    return 0


def cmd_auth(args: list[str]) -> int:
    if not args or args[0].lower() != "vk":
        print("Поддерживается только: python main.py auth vk")
        return 2
    config = load_config()
    try:
        get_source("vk").auth_interactive(config, log=print)
    except KeyboardInterrupt:
        print("\nОтменено.")
        return 130
    except Exception as exc:
        print(f"Ошибка авторизации: {exc}")
        return 1
    return 0


def cmd_scan() -> int:
    config = load_config()
    tracks = scan_library(config.music_dir)
    print(f"Готово: {len(tracks)} треков, манифест: {manifest_path(config.music_dir)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0 if args else 2
    cmd = args[0].lower()
    if cmd == "run":
        return cmd_run(args[1] if len(args) > 1 else None)
    if cmd == "web":
        return cmd_web()
    if cmd == "auth":
        return cmd_auth(args[1:])
    if cmd == "scan":
        return cmd_scan()
    print(f"Неизвестная команда: {cmd}\n")
    print(USAGE)
    return 2
