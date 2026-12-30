"""Ядро авто-режима: очередь, батчи, ID, асинхронное исполнение запросов.

Обе стороны используют один класс:
  - локальная программа -> submit() -> элемент-запрос в исходящую очередь,
    Future ждёт элемент-ответ с тем же id;
  - транспорт забирает пачку(и) из очереди (take_batch) и передаёт байты
    (serialize_batch) своим каналом;
  - принятая пачка -> handle_incoming_batch(): ответы завершают Future,
    запросы асинхронно исполняются HTTP-вызовом к локальной цели, а ответ
    кладётся в исходящую очередь.
"""

from __future__ import annotations

import base64
import threading
from collections import OrderedDict, deque
from concurrent.futures import Future, ThreadPoolExecutor

from . import auto_http as ah
from . import auto_proto as ap

MAX_COMPLETED = 512


class AutoHub:
    def __init__(self, side: str, *, http_timeout_s: float = 30.0,
                 batch_max_bytes: int = 65536, max_workers: int = 8,
                 call_fn=None):
        if side not in ("arm", "varm"):
            raise ValueError("side: arm или varm")
        self.side = side
        self._lock = threading.RLock()
        self._cv = threading.Condition(self._lock)
        self._q: deque[dict] = deque()
        self._counter = 0
        self._pending: dict[str, Future] = {}
        self._completed: OrderedDict[str, dict] = OrderedDict()
        self._in_flight: set[str] = set()
        self._gen = 0
        self._batch_max = int(batch_max_bytes)
        self._http_timeout = float(http_timeout_s)
        self._call_fn = call_fn or ah.http_call
        self._pool = ThreadPoolExecutor(max_workers=max_workers,
                                        thread_name_prefix=f"auto-{side}")
        self.stats = {
            "sent_batches": 0, "recv_batches": 0, "sent_items": 0,
            "recv_items": 0, "executed": 0, "errors": 0, "last_error": "",
        }

    # ---------- локальные программы ----------

    def submit(self, method: str, url: str, headers=None, body: bytes = b"") -> Future:
        """Поставить локальный запрос в очередь; Future вернёт элемент-ответ."""
        method = str(method).upper()
        headers = ah.clean_headers(headers or {})
        ah.validate_local_url(url)
        with self._lock:
            self._counter += 1
            rid = f"{self.side}-{self._counter}"
            item = ap.make_request(rid, method, url, headers, body)
            fut: Future = Future()
            fut.rid = rid
            self._pending[rid] = fut
            self._q.append(item)
            self._cv.notify_all()
        return fut

    def forget(self, rid: str) -> None:
        with self._lock:
            self._pending.pop(rid, None)

    # ---------- исходящая очередь ----------

    def has_outgoing(self) -> bool:
        with self._lock:
            return bool(self._q)

    def queue_len(self) -> int:
        with self._lock:
            return len(self._q)

    def take_batch(self, max_bytes: int | None = None) -> list[dict] | None:
        """Забрать голову очереди пачкой (весь готовый префикс до лимита).

        Один элемент никогда не дробится: если он один больше лимита — уходит
        отдельной пачкой. Ожидания накопления нет.
        """
        limit = self._batch_max if max_bytes is None else int(max_bytes)
        with self._lock:
            if not self._q:
                return None
            batch: list[dict] = []
            while self._q:
                cand = batch + [self._q[0]]
                if batch and ap.batch_size(cand) > limit:
                    break
                batch.append(self._q.popleft())
            return batch

    def requeue_front(self, items: list[dict]) -> None:
        """Вернуть неотправленную пачку в голову очереди (порядок сохранён)."""
        with self._lock:
            for it in reversed(items):
                self._q.appendleft(it)
            self._cv.notify_all()

    def enqueue_item(self, item: dict) -> None:
        with self._lock:
            self._q.append(item)
            self._cv.notify_all()

    def fail_items(self, items: list[dict], error: str) -> None:
        """Элементы пачки не удалось отправить: запросы-клиенты получают ошибку,
        ответы отбрасываются (их запросчик сам получит таймаут)."""
        for it in items:
            if it.get("type") != "req":
                continue
            rid = it.get("id")
            with self._lock:
                fut = self._pending.pop(rid, None)
            if fut is not None and not fut.done():
                fut.set_result({"id": rid, "type": "resp", "error": error})
        with self._lock:
            self.stats["errors"] += len(items)
            self.stats["last_error"] = error

    # ---------- входящие пачки ----------

    def handle_incoming_batch(self, items: list[dict]) -> None:
        with self._lock:
            gen = self._gen
            self.stats["recv_batches"] += 1
            self.stats["recv_items"] += len(items)
        for item in items:
            if item.get("type") == "resp":
                self._on_response(item)
            else:
                self._on_request(item, gen)

    def _on_response(self, item: dict) -> None:
        with self._lock:
            fut = self._pending.pop(item.get("id"), None)
        if fut is not None and not fut.done():
            fut.set_result(item)

    def _on_request(self, item: dict, gen: int) -> None:
        rid = item["id"]
        cached = None
        with self._lock:
            if gen != self._gen:
                return
            if rid in self._completed:
                cached = self._completed[rid]
            elif rid in self._in_flight:
                return  # уже исполняется — повтор не нужен
            else:
                self._in_flight.add(rid)
        if cached is not None:
            self.enqueue_item(dict(cached))  # повторная доставка — шлём кэш ответа
            return
        try:
            self._pool.submit(self._execute_request, item, gen)
        except Exception as e:  # пул не принял — отвечаем ошибкой
            self._finish_request(item["id"], ap.make_error_response(rid, f"очередь исполнения: {e}"), gen)

    def _execute_request(self, item: dict, gen: int) -> None:
        rid = item["id"]
        try:
            body = base64.b64decode((item.get("body_b64") or "").encode("ascii")) if item.get("body_b64") else b""
            try:
                status, headers, resp_body = self._call_fn(
                    item.get("method", "GET"), item["url"],
                    item.get("headers") or {}, body, self._http_timeout,
                )
                resp = ap.make_response(rid, status, headers, resp_body)
            except Exception as e:
                resp = ap.make_error_response(rid, str(e))
            self._finish_request(rid, resp, gen)
        except Exception as e:  # совсем неожиданное — не оставляем запрос без ответа
            self._finish_request(rid, ap.make_error_response(rid, f"внутренняя ошибка: {e}"), gen)

    def _finish_request(self, rid: str, resp: dict, gen: int) -> None:
        with self._lock:
            self._in_flight.discard(rid)
            if gen != self._gen:
                return
            self._completed[rid] = resp
            while len(self._completed) > MAX_COMPLETED:
                self._completed.popitem(last=False)
            self.stats["executed"] += 1
            if resp.get("error"):
                self.stats["errors"] += 1
                self.stats["last_error"] = resp["error"]
            self._q.append(resp)
            self._cv.notify_all()

    # ---------- сброс / состояние ----------

    def abort_all(self, message: str = "Прервано переключением режима") -> None:
        """Очистить очередь, провалить ожидающие Future, отменить in-flight."""
        with self._lock:
            self._gen += 1
            pending = list(self._pending.values())
            self._pending.clear()
            self._q.clear()
            self._completed.clear()
            for fut in pending:
                if not fut.done():
                    fut.set_result({"id": "", "type": "resp", "error": message})
            self._in_flight.clear()

    def is_busy(self) -> bool:
        with self._lock:
            return bool(self._q) or bool(self._pending) or bool(self._in_flight)

    def pending_count(self) -> int:
        with self._lock:
            return len(self._pending)

    def get_state(self) -> dict:
        with self._lock:
            return {
                "queue": len(self._q),
                "pending": len(self._pending),
                "in_flight": len(self._in_flight),
                "busy": bool(self._q) or bool(self._pending) or bool(self._in_flight),
                **self.stats,
            }
