"""HTTP-исполнитель авто-режима: запрос к локальной цели (только localhost).

Программа на другой стороне передала `{method, url, headers, body_b64}`;
мост на этой стороне делает запрос к `url` (только 127.0.0.1/localhost/::1)
и возвращает `(status, headers, body)`.
"""

from __future__ import annotations

import base64
import urllib.error
import urllib.parse
import urllib.request

from . import auto_proto as ap

# Заголовки, которые не переносим между сторонами (hop-by-hop + задаёт транспорт).
DROP_HEADERS = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "transfer-encoding", "upgrade", "host", "content-length",
}
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


class AutoHttpError(ValueError):
    """Ошибка валидации локального HTTP-запроса."""


def validate_local_url(url: str) -> str:
    if not isinstance(url, str) or not url:
        raise AutoHttpError("url: пустая строка")
    try:
        p = urllib.parse.urlsplit(url)
        _ = p.port
    except ValueError as e:
        raise AutoHttpError(f"url: {e}") from e
    if p.scheme not in ("http", "https"):
        raise AutoHttpError("url: только http/https")
    host = (p.hostname or "").lower()
    if host not in LOCAL_HOSTS:
        raise AutoHttpError("url: только localhost (127.0.0.1 / localhost / ::1)")
    return url


def clean_headers(headers) -> dict:
    out = {}
    if not headers:
        return out
    for k, v in headers.items():
        if not isinstance(k, str) or not isinstance(v, str):
            continue
        if k.lower() in DROP_HEADERS:
            continue
        out[k] = v
    return out


def request_from_envelope(payload) -> tuple[str, str, dict, bytes]:
    """POST-конверт программы -> (method, url, headers, body_bytes)."""
    if not isinstance(payload, dict):
        raise AutoHttpError("ожидается JSON-объект")
    method = payload.get("method", "GET")
    if not isinstance(method, str) or not method.strip():
        raise AutoHttpError("method: непустая строка")
    method = method.strip().upper()
    if not method.isalnum():
        raise AutoHttpError("method: недопустимые символы")
    url = validate_local_url(payload.get("url", ""))
    headers = payload.get("headers") or {}
    if not isinstance(headers, dict):
        raise AutoHttpError("headers: ожидается объект")
    body_b64 = payload.get("body_b64") or ""
    if not isinstance(body_b64, str):
        raise AutoHttpError("body_b64: ожидается строка")
    try:
        body = base64.b64decode(body_b64.encode("ascii"), validate=True) if body_b64 else b""
    except Exception as e:
        raise AutoHttpError(f"body_b64: не base64 ({e})") from e
    return method, url, clean_headers(headers), body


def http_call(method: str, url: str, headers: dict, body: bytes,
              timeout_s: float = 30.0) -> tuple[int, dict, bytes]:
    """Запрос к локальной цели. Возвращает (status, headers, body).

    HTTP-ошибки (4xx/5xx) — это нормальный ответ цели. Сетевые ошибки —
    исключение (вызывающий превратит его в элемент-ошибку).
    """
    validate_local_url(url)
    method = method.upper()
    data = body if body else (b"" if method in ("POST", "PUT", "PATCH") else None)
    req = urllib.request.Request(url, data=data, headers=clean_headers(headers), method=method)
    try:
        with urllib.request.urlopen(req, timeout=float(timeout_s)) as resp:
            status = int(resp.status)
            hdrs = {k: v for k, v in resp.headers.items()
                    if k.lower() not in ("content-length", "transfer-encoding", "connection")}
            return status, hdrs, resp.read()
    except urllib.error.HTTPError as e:
        hdrs = {}
        try:
            hdrs = {k: v for k, v in (e.headers.items() if e.headers else [])
                    if k.lower() not in ("content-length", "transfer-encoding", "connection")}
            body_out = e.read()
        except Exception:
            body_out = b""
        return int(e.code), hdrs, body_out
    except Exception as e:
        raise AutoHttpError(f"запрос к цели не удался: {e}") from e
