"""Entry point: python main.py (or uvicorn main:app)."""
from __future__ import annotations

import os

import uvicorn

from server.app import create_app
from server.config import load_config

CFG = load_config()
app = create_app(CFG)

if __name__ == "__main__":
    host = os.environ.get("HOST", CFG["server"]["host"])
    port = int(os.environ.get("PORT", CFG["server"]["port"]))
    uvicorn.run(app, host=host, port=port, log_level="info", access_log=False)
