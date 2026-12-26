"""
canonical_json(): sorted keys, compact separators, UTF-8, exactly the bytes of
web/src/core/canonical.ts (JSON.stringify of the deep-sorted value). The browser re-hashes what the
server signs (audit chain, licences, passports), so numbers are written the way JavaScript writes
them (1.0 → "1", 1e-7 → "1e-7") and a key whose value is UNSET is dropped like `undefined`.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any


class _Unset:
    """JavaScript's `undefined`: a key holding it is left out of the canonical JSON."""

    _instance: "_Unset | None" = None

    def __new__(cls) -> "_Unset":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "UNSET"

    def __bool__(self) -> bool:
        return False


UNSET: Any = _Unset()


def js_number(x: float | int) -> str:
    """Number.prototype.toString() for a finite number (JSON.stringify writes NaN and ±Infinity as null)."""
    if isinstance(x, bool):
        raise TypeError("bool is not a number")
    if isinstance(x, int):
        return str(x)
    if isinstance(x, Decimal):
        x = float(x)
    if not math.isfinite(x):
        return "null"
    if x == 0:
        return "0"
    sign = "-" if x < 0 else ""
    # repr() gives the shortest digits that round-trip, as JavaScript does; only the layout differs.
    d = Decimal(repr(abs(x)))
    _, digits_t, exp = d.as_tuple()
    digits = "".join(map(str, digits_t)).rstrip("0") or "0"
    exp += len("".join(map(str, digits_t))) - len(digits)
    k = len(digits)
    n = exp + k
    if k <= n <= 21:
        out = digits + "0" * (n - k)
    elif 0 < n <= 21:
        out = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        out = "0." + "0" * (-n) + digits
    else:
        e = n - 1
        out = digits[0] + ("." + digits[1:] if k > 1 else "") + "e" + ("+" if e > 0 else "-") + str(abs(e))
    return sign + out


def _dump(value: Any, out: list[str]) -> None:
    if value is None or value is UNSET:
        out.append("null")
    elif value is True:
        out.append("true")
    elif value is False:
        out.append("false")
    elif isinstance(value, (int, float, Decimal)):
        out.append(js_number(value))
    elif isinstance(value, str):
        out.append(json.dumps(value, ensure_ascii=False))
    elif isinstance(value, dict):
        out.append("{")
        first = True
        # JavaScript sorts keys by UTF-16 code units: same order as code points outside the astral planes.
        for key in sorted(value.keys(), key=lambda k: str(k).encode("utf-16-be")):
            v = value[key]
            if v is UNSET:
                continue
            if not first:
                out.append(",")
            first = False
            out.append(json.dumps(str(key), ensure_ascii=False))
            out.append(":")
            _dump(v, out)
        out.append("}")
    elif isinstance(value, (list, tuple)):
        out.append("[")
        for i, v in enumerate(value):
            if i:
                out.append(",")
            _dump(v, out)
        out.append("]")
    elif isinstance(value, datetime):
        out.append(json.dumps(iso_ms(value)))
    else:
        raise TypeError(f"canonical_json: type non pris en charge {type(value).__name__}")


def canonical_json(value: Any) -> str:
    out: list[str] = []
    _dump(value, out)
    return "".join(out)


def sha256_hex(data: str | bytes) -> str:
    return hashlib.sha256(data.encode("utf-8") if isinstance(data, str) else data).hexdigest()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc(d: datetime) -> datetime:
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)


def iso_ms(d: datetime | str) -> str:
    """Date.prototype.toISOString(): 2026-12-26T10:00:00.123Z."""
    if isinstance(d, str):
        d = parse_iso(d)
    d = _utc(d)
    return d.strftime("%Y-%m-%dT%H:%M:%S.") + f"{d.microsecond // 1000:03d}Z"


def now_iso(d: datetime | None = None) -> str:
    """nowIso() of canonical.ts: toISOString() without the milliseconds, « +00:00 » instead of « Z »."""
    return _utc(d or utc_now()).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def parse_iso(s: str) -> datetime:
    """An ISO 8601 date from the browser or the base (« Z » accepted)."""
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return _utc(datetime.fromisoformat(s))


def epoch_ms(d: datetime) -> int:
    return int(_utc(d).timestamp() * 1000)


def short_hash(hexa: str, n: int = 10) -> str:
    return f"{hexa[:n]}…" if len(hexa) > n else hexa


def char_len(text: str) -> int:
    """[...text].length: code points, as the browser counts them."""
    return len(text)
