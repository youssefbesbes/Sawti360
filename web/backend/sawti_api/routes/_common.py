"""Small shared pieces of the routes (zod-like string helpers)."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BeforeValidator


def _strip(v: Any) -> Any:
    return v.strip() if isinstance(v, str) else v


def _strip_lower(v: Any) -> Any:
    return v.strip().lower() if isinstance(v, str) else v


Trimmed = Annotated[str, BeforeValidator(_strip)]
TrimmedLower = Annotated[str, BeforeValidator(_strip_lower)]
