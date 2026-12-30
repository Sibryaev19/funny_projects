"""Протокол авто-режима auto_bridge: элементы запрос/ответ, пачки, управление.

Элемент — словарь JSON:
  запрос:   {"id","type":"req","method","url","headers":{},"body_b64":""}
  ответ:    {"id","type":"resp","status":int,"headers":{},"body_b64":""}
  ошибка:   {"id","type":"resp","error":"текст"}
Пачка (передача) = MAGIC + компактный JSON-список элементов (порядок сохранён).
Один элемент целиком лежит в одной пачке; пачка может дробиться на кадры
канала. Управление — маленький JSON в кадре KIND_CTRL.
"""

from __future__ import annotations

import base64
import json

MAGIC = b"FPAUTO1"
MAX_BATCH_BYTES = 8 * 1024 * 1024
MAX_HEADERS = 64


class AutoProtoError(ValueError):
    """Некорректный элемент/пачка/управление."""


def _b64e(data: bytes) -> str:
    return base64.b64encode(bytes(data)).decode("ascii")


def _b64d(text: str) -> bytes:
    if not isinstance(text, str):
        raise AutoProtoError("body_b64: ожидается строка")
    try:
        return base64.b64decode(text.encode("ascii"), validate=True)
    except Exception as e:
        raise AutoProtoError(f"body_b64: не base64 ({e})") from e


def _headers(value) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise AutoProtoError("headers: ожидается объект")
    out = {}
    for k, v in value.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise AutoProtoError("headers: ключи и значения — строки")
        if len(out) >= MAX_HEADERS:
            raise AutoProtoError(f"headers: больше {MAX_HEADERS} заголовков")
        out[k] = v
    return out


def _check_id(value) -> str:
    if not isinstance(value, str) or not value or len(value) > 128:
        raise AutoProtoError("id: непустая строка до 128 символов")
    return value


def make_request(id: str, method: str, url: str, headers=None, body: bytes = b"") -> dict:
    return {
        "id": _check_id(id),
        "type": "req",
        "method": str(method).upper(),
        "url": str(url),
        "headers": _headers(headers),
        "body_b64": _b64e(body or b""),
    }


def make_response(id: str, status: int, headers=None, body: bytes = b"") -> dict:
    st = int(status)
    if not 0 <= st <= 999:
        raise AutoProtoError("status: вне диапазона")
    return {
        "id": _check_id(id),
        "type": "resp",
        "status": st,
        "headers": _headers(headers),
        "body_b64": _b64e(body or b""),
    }


def make_error_response(id: str, error: str) -> dict:
    return {"id": _check_id(id), "type": "resp", "error": str(error)}


def validate_item(item) -> dict:
    """Проверяет и нормализует элемент; возвращает словарь с теми же полями."""
    if not isinstance(item, dict):
        raise AutoProtoError("элемент: ожидается объект")
    _check_id(item.get("id"))
    kind = item.get("type")
    if kind == "req":
        if not isinstance(item.get("method"), str) or not item["method"]:
            raise AutoProtoError("method: непустая строка")
        if not isinstance(item.get("url"), str) or not item["url"]:
            raise AutoProtoError("url: непустая строка")
        out = {
            "id": item["id"],
            "type": "req",
            "method": item["method"].upper(),
            "url": item["url"],
            "headers": _headers(item.get("headers")),
            "body_b64": item.get("body_b64") or "",
        }
        _b64d(out["body_b64"])
        return out
    if kind == "resp":
        if "error" in item and item.get("error"):
            return {"id": item["id"], "type": "resp", "error": str(item["error"])}
        if "status" not in item:
            raise AutoProtoError("resp: нужен status или error")
        try:
            st = int(item["status"])
        except (TypeError, ValueError):
            raise AutoProtoError("status: ожидается целое")
        out = {
            "id": item["id"],
            "type": "resp",
            "status": st,
            "headers": _headers(item.get("headers")),
            "body_b64": item.get("body_b64") or "",
        }
        _b64d(out["body_b64"])
        return out
    raise AutoProtoError(f"type: неизвестный тип {kind!r}")


def serialize_batch(items: list[dict]) -> bytes:
    """Пачка элементов -> байты передачи (MAGIC + JSON-список)."""
    if not isinstance(items, list) or not items:
        raise AutoProtoError("пачка пуста")
    normalized = [validate_item(it) for it in items]
    raw = json.dumps(normalized, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    data = MAGIC + raw
    if len(data) > MAX_BATCH_BYTES:
        raise AutoProtoError(f"пачка больше {MAX_BATCH_BYTES} байт")
    return data


def parse_batch(data: bytes) -> list[dict]:
    """Байты передачи -> список элементов (порядок сохранён)."""
    if not isinstance(data, (bytes, bytearray)) or not bytes(data).startswith(MAGIC):
        raise AutoProtoError("нет сигнатуры авто-пачки")
    if len(data) > MAX_BATCH_BYTES:
        raise AutoProtoError("пачка слишком большая")
    try:
        parsed = json.loads(bytes(data[len(MAGIC):]).decode("utf-8"))
    except Exception as e:
        raise AutoProtoError(f"JSON пачки не читается: {e}") from e
    if not isinstance(parsed, list) or not parsed:
        raise AutoProtoError("пачка: ожидается непустой список")
    return [validate_item(it) for it in parsed]


def batch_size(items: list[dict]) -> int:
    return len(serialize_batch(items))


def encode_ctrl(op: str, **fields) -> bytes:
    """Полезная нагрузка кадра KIND_CTRL."""
    if not isinstance(op, str) or not op:
        raise AutoProtoError("op: непустая строка")
    payload = dict(fields)
    payload["op"] = op
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def decode_ctrl(payload: bytes) -> dict:
    try:
        data = json.loads(bytes(payload).decode("utf-8"))
    except Exception as e:
        raise AutoProtoError(f"ctrl JSON не читается: {e}") from e
    if not isinstance(data, dict) or not isinstance(data.get("op"), str) or not data["op"]:
        raise AutoProtoError("ctrl: нужен op")
    return data


def item_to_envelope(item: dict) -> dict:
    """Элемент-ответ -> ответ локального API программам."""
    if item.get("error"):
        return {"error": str(item["error"])}
    return {
        "status": int(item.get("status", 0)),
        "headers": item.get("headers") or {},
        "body_b64": item.get("body_b64") or "",
    }
