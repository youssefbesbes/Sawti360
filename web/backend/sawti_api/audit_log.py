"""
The platform's audit log: ONE SHA-256 chain for everybody, exactly the format of src/core/audit.ts, so
the browser's verifyChain() checks what the base holds. Appends are serialized by a transaction-level
advisory lock: no two entries get the same index, and each one links to the real previous head.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .core.audit import GENESIS, entry_hash
from .core.canonical import canonical_json, now_iso, sha256_hex
from .db import Conn, fetch, fetchrow

AUDIT_LOCK = 360360


def to_entry(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "index": r["idx"],
        "timestamp": r["ts"],
        "actor": r["actor"],
        "action": r["action"],
        "payload_hash": r["payload_hash"],
        "decision": r["decision"],
        "prev_hash": r["prev_hash"],
        "entry_hash": r["entry_hash"],
    }


async def append_audit(
    conn: Conn,
    actor: str,
    action: str,
    payload: Any,
    decision: str = "",
    *,
    project_id: str | None = None,
    account_id: str | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Appends one entry. Inside a transaction, the entry commits (or rolls back) with it."""
    async with conn.transaction():
        await conn.execute("select pg_advisory_xact_lock($1::bigint)", AUDIT_LOCK)
        head = await fetchrow(conn, "select idx, entry_hash from public.audit_entries order by idx desc limit 1")
        draft = {
            "index": head["idx"] + 1 if head else 0,
            "timestamp": now_iso(at),
            "actor": actor,
            "action": action,
            "payload_hash": sha256_hex(canonical_json(payload)),
            "decision": decision,
            "prev_hash": head["entry_hash"] if head else GENESIS,
        }
        entry = {**draft, "entry_hash": entry_hash(draft)}
        await conn.execute(
            """insert into public.audit_entries (idx, ts, actor, action, payload_hash, decision, prev_hash, entry_hash, project_id, account_id)
               values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)""",
            entry["index"], entry["timestamp"], actor, action, entry["payload_hash"], decision, entry["prev_hash"], entry["entry_hash"], project_id, account_id,
        )
        return entry


async def read_journal(conn: Conn, *, project_id: str | None = None, upto_index: int | None = None) -> list[dict[str, Any]]:
    rs = await fetch(
        conn,
        """select idx, ts, actor, action, payload_hash, decision, prev_hash, entry_hash from public.audit_entries
           where ($1::text is null or project_id = $1) and ($2::int is null or idx <= $2) order by idx""",
        project_id, upto_index,
    )
    return [to_entry(r) for r in rs]


async def journal_head(conn: Conn) -> dict[str, Any]:
    row = await fetchrow(conn, "select idx, entry_hash from public.audit_entries order by idx desc limit 1")
    return {"count": row["idx"] + 1, "head": row["entry_hash"]} if row else {"count": 0, "head": GENESIS}
