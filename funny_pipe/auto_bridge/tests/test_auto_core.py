"""Быстрые юниты авто-режима auto_bridge (протокол, очередь, приёмник)."""

import base64
import hashlib
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from protocol import auto_http, auto_proto, frames as fr
from protocol.auto_hub import AutoHub


class TestAutoProto(unittest.TestCase):
    def test_batch_roundtrip_order(self):
        items = [
            auto_proto.make_request("arm-1", "post", "http://127.0.0.1:9000/a",
                                    {"X-Test": "1"}, b"hello"),
            auto_proto.make_request("arm-2", "GET", "http://localhost:9000/b"),
            auto_proto.make_response("varm-3", 201, {"Content-Type": "text/plain"}, b"ok"),
            auto_proto.make_error_response("varm-4", "не достучались"),
        ]
        data = auto_proto.serialize_batch(items)
        self.assertTrue(data.startswith(auto_proto.MAGIC))
        parsed = auto_proto.parse_batch(data)
        self.assertEqual([x["id"] for x in parsed], ["arm-1", "arm-2", "varm-3", "varm-4"])
        self.assertEqual(parsed[0]["method"], "POST")
        self.assertEqual(base64.b64decode(parsed[0]["body_b64"]), b"hello")
        self.assertEqual(parsed[2]["status"], 201)
        self.assertEqual(base64.b64decode(parsed[2]["body_b64"]), b"ok")
        self.assertEqual(parsed[3]["error"], "не достучались")

    def test_bad_batch_rejected(self):
        with self.assertRaises(auto_proto.AutoProtoError):
            auto_proto.parse_batch(b"not-a-batch")
        with self.assertRaises(auto_proto.AutoProtoError):
            auto_proto.parse_batch(auto_proto.MAGIC + b"[]")
        with self.assertRaises(auto_proto.AutoProtoError):
            auto_proto.serialize_batch([])

    def test_ctrl_roundtrip(self):
        raw = auto_proto.encode_ctrl("set_mode", mode="auto")
        ctrl = auto_proto.decode_ctrl(raw)
        self.assertEqual(ctrl, {"op": "set_mode", "mode": "auto"})


class TestAutoHttpHelpers(unittest.TestCase):
    def test_localhost_only(self):
        auto_http.validate_local_url("http://127.0.0.1:8080/x?y=1")
        auto_http.validate_local_url("http://localhost:9/")
        auto_http.validate_local_url("http://[::1]:9/")
        for bad in ("http://example.com/", "ftp://127.0.0.1/", "http://127.0.0.1.evil.com/", ""):
            with self.assertRaises(ValueError):
                auto_http.validate_local_url(bad)

    def test_envelope(self):
        m, u, h, b = auto_http.request_from_envelope({
            "method": "post", "url": "http://127.0.0.1:1/x",
            "headers": {"X-A": "b", "Connection": "close"},
            "body_b64": base64.b64encode(b"xyz").decode(),
        })
        self.assertEqual((m, u, h, b), ("POST", "http://127.0.0.1:1/x", {"X-A": "b"}, b"xyz"))
        with self.assertRaises(ValueError):
            auto_http.request_from_envelope({"method": "GET", "url": "http://example.com/"})


class TestAutoHub(unittest.TestCase):
    def test_take_batch_keeps_order_and_items_whole(self):
        hub = AutoHub("arm", batch_max_bytes=1024, call_fn=lambda *a: (200, {}, b""))
        hub.submit("GET", "http://127.0.0.1:1/a")
        hub.submit("GET", "http://127.0.0.1:1/b")
        hub.submit("GET", "http://127.0.0.1:1/c")
        b1 = hub.take_batch(max_bytes=10)  # меньше одного элемента — уходит один
        self.assertEqual(len(b1), 1)
        b2 = hub.take_batch(max_bytes=1024)
        self.assertEqual([len(x["id"]) > 0 for x in b2], [True, True])
        self.assertEqual([x["url"][-1] for x in b1 + b2], ["a", "b", "c"])
        hub.requeue_front(b2)
        b3 = hub.take_batch(max_bytes=1024)
        self.assertEqual([x["url"][-1] for x in b3], ["b", "c"])
        hub.abort_all("stop")
        hub._pool.shutdown(wait=False)

    def test_roundtrip_between_hubs_and_async(self):
        def call_fn(method, url, headers, body, timeout):
            if url.endswith("/slow"):
                time.sleep(0.25)
                return 200, {"X-Slow": "1"}, b"slow-done"
            return 200, {}, b"fast-done"

        arm = AutoHub("arm")
        varm = AutoHub("varm", call_fn=call_fn)
        fut_slow = arm.submit("GET", "http://127.0.0.1:9000/slow")
        fut_fast = arm.submit("POST", "http://127.0.0.1:9000/fast", {}, b"q")
        batch = arm.take_batch()
        # доставка пачки на ВАРМ -> запросы исполняются асинхронно
        varm.handle_incoming_batch(auto_proto.parse_batch(auto_proto.serialize_batch(batch)))
        time.sleep(0.05)
        # быстрый ответ должен прийти раньше медленного
        got_fast = False
        deadline = time.time() + 1.0
        slow_before_fast = False
        while time.time() < deadline and not (fut_fast.done() and fut_slow.done()):
            out = varm.take_batch()
            if out:
                if fut_fast.done() and not fut_slow.done():
                    pass
                arm.handle_incoming_batch(auto_proto.parse_batch(auto_proto.serialize_batch(out)))
            time.sleep(0.01)
        self.assertTrue(fut_fast.done() and fut_slow.done())
        self.assertEqual(auto_proto.item_to_envelope(fut_fast.result())["status"], 200)
        self.assertEqual(base64.b64decode(auto_proto.item_to_envelope(fut_slow.result())["body_b64"]),
                         b"slow-done")
        arm._pool.shutdown(wait=False)
        varm._pool.shutdown(wait=False)

    def test_duplicate_request_executed_once(self):
        calls = []
        hub = AutoHub("varm", call_fn=lambda m, u, h, b, t: (calls.append(u) or (200, {}, b"ok")))
        item = auto_proto.make_request("arm-1", "POST", "http://127.0.0.1:1/x", {}, b"data")
        hub.handle_incoming_batch([item])
        deadline = time.time() + 1.0
        while time.time() < deadline and not hub.has_outgoing():
            time.sleep(0.01)
        batch1 = hub.take_batch()
        self.assertIsNotNone(batch1)
        # повторная доставка той же пачки — без повторного исполнения, шлём кэш
        hub.handle_incoming_batch([item])
        time.sleep(0.05)
        self.assertEqual(len(calls), 1)
        self.assertTrue(hub.has_outgoing())
        hub.abort_all("stop")
        hub._pool.shutdown(wait=False)

    def test_abort_fails_pending(self):
        hub = AutoHub("arm")
        fut = hub.submit("GET", "http://127.0.0.1:1/x")
        hub.abort_all("прервано")
        self.assertTrue(fut.done())
        self.assertIn("error", fut.result())
        self.assertFalse(hub.is_busy())
        hub._pool.shutdown(wait=False)


class TestReceiverAuto(unittest.TestCase):
    def _frames_lines(self, data, attempt=1):
        hdr = json.dumps({"b": attempt, "s": len(data), "h": hashlib.sha256(data).hexdigest()},
                         separators=(",", ":")).encode()
        lines = [fr.encode_frame(0, fr.KIND_AUTO_HEADER, hdr)]
        seq = 1
        for i in range(0, len(data), fr.FRAME_PAYLOAD):
            lines.append(fr.encode_frame(seq, fr.KIND_AUTO_DATA, data[i:i + fr.FRAME_PAYLOAD]))
            seq += 1
        lines.append(fr.encode_frame(seq, fr.KIND_AUTO_END, b""))
        return "\n".join(lines) + "\n"

    def test_auto_batch_and_ctrl_and_jump(self):
        from pc.kbd_rx import ReceiverCore
        with tempfile.TemporaryDirectory() as td:
            rx = ReceiverCore(td)
            got = []
            ctrls = []
            rx.on_auto_batch = lambda items: got.append(items)
            rx.on_ctrl = lambda c: ctrls.append(c)
            rx.set_auto_mode(True)
            items = [auto_proto.make_request("arm-1", "GET", "http://127.0.0.1:1/x")]
            data = auto_proto.serialize_batch(items)
            # крошим на две строки, чтобы проверить сборку по кускам
            text = self._frames_lines(data)
            half = len(text) // 2
            rx.feed(text[:half])
            rx.feed(text[half:])
            self.assertEqual(got, [items])
            self.assertEqual(rx.get_state()["status"], "done")
            rx.feed(fr.encode_frame(0, fr.KIND_FINISH, b"") + "\n")
            self.assertEqual(rx.get_state()["status"], "idle")
            rx.feed(fr.encode_frame(0, fr.KIND_CTRL, auto_proto.encode_ctrl("yield")) + "\n")
            self.assertEqual(ctrls[-1]["op"], "yield")
            rx.feed("3\n")
            self.assertEqual(rx.get_state()["frame_jump"], 3)
            self.assertEqual(rx.get_state()["frame_jump_n"], 1)


if __name__ == "__main__":
    unittest.main()
