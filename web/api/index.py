"""Vercel entry point: the FastAPI app of web/backend (every /api/* request is rewritten here by vercel.json)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from sawti_api.main import app  # noqa: E402

__all__ = ["app"]
