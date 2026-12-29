"""Dev helper: serve the app behind a /proxy/9000 prefix (emulates JupyterHub proxy).

Run from project root: python .for_agent/test/proxy_dev.py
Then open http://127.0.0.1:8123/proxy/9000/ in a browser.
"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

import uvicorn  # noqa: E402

from server.app import create_app  # noqa: E402
from server.config import load_config  # noqa: E402

PREFIX = "/proxy/9000"


class PrefixStrip:
    def __init__(self, app, prefix):
        self.app = app
        self.prefix = prefix

    async def __call__(self, scope, receive, send):
        if scope.get("type") in ("http", "websocket"):
            path = scope.get("path", "")
            if path == self.prefix or path.startswith(self.prefix + "/"):
                scope = dict(scope)
                scope["path"] = path[len(self.prefix):] or "/"
                if "raw_path" in scope and scope["raw_path"]:
                    rp = scope["raw_path"]
                    scope["raw_path"] = rp[len(self.prefix):] or b"/"
        await self.app(scope, receive, send)


if __name__ == "__main__":
    cfg = load_config()
    if os.environ.get("WG_TEST_CHEST") == "1":
        cfg["world"]["room_clear_chest_chance"] = 1.0
    tmp = tempfile.mkdtemp(prefix="wg_proxy_profiles_")
    app = create_app(cfg, profile_path=os.path.join(tmp, "players.json"))
    uvicorn.run(PrefixStrip(app, PREFIX), host="127.0.0.1", port=8123, log_level="info", access_log=False)
