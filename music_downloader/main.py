#!/usr/bin/env python3
"""Универсальный скачиватель музыки: CLI по task.env и локальное веб-приложение."""

from __future__ import annotations

import sys

from interfaces.cli import main

if __name__ == "__main__":
    sys.exit(main())
