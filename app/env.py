"""Minimal .env loader so setup is just `cp .env.example .env`. Real env vars win.

Imported first by app.main, because geo.py reads APP_USER_AGENT at import time.
"""

import os
from pathlib import Path

_ENV = Path(__file__).resolve().parent.parent / ".env"
if _ENV.exists():
    for line in _ENV.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            if v.strip():
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
