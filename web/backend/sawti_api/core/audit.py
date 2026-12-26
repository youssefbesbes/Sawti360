"""Audit chain format of web/src/core/audit.ts: entry_hash covers every field except itself."""

from __future__ import annotations

from typing import Any

from .canonical import canonical_json, sha256_hex

GENESIS = "0" * 64


def entry_hash(entry: dict[str, Any]) -> str:
    rest = {k: v for k, v in entry.items() if k != "entry_hash"}
    return sha256_hex(canonical_json(rest))


def verify_chain(entries: list[dict[str, Any]]) -> dict[str, Any]:
    prev = GENESIS
    for i, e in enumerate(entries):
        if e["prev_hash"] != prev or entry_hash(e) != e["entry_hash"] or e["index"] != i:
            return {"ok": False, "brokenAt": i}
        prev = e["entry_hash"]
    return {"ok": True, "brokenAt": None}


def head_hash(entries: list[dict[str, Any]]) -> str:
    return entries[-1]["entry_hash"] if entries else GENESIS
