"""A4 · audit journal in the base (port of web/server/audit.test.ts). The module's base starts with the demo journal."""

from __future__ import annotations

import asyncio

import asyncpg
import pytest

from conftest import _connect
from sawti_api.db import _init
from helpers import vectors
from sawti_api.audit_log import append_audit, journal_head, read_journal
from sawti_api.core.canonical import parse_iso
from sawti_api.core.audit import verify_chain


def test_same_hash_as_the_browsers_append_entry(pg):
    v = vectors()["audit"]
    assert len(pg.journal()) == v["entry"]["index"]  # nothing written since the seed
    entry = pg._run(lambda c: append_audit(c, "Nour Films", "TEXTE_VALIDE", {"segment": "s1"}, "VALIDE", at=parse_iso(v["at"])))
    assert entry == v["entry"]
    assert pg.journal()[-1] == v["entry"]


def test_ten_parallel_appends_give_a_linked_chain_the_browser_validates(pg):
    start = len(pg.journal())

    async def go():
        pool = await asyncpg.create_pool(pg.url, min_size=1, max_size=10, statement_cache_size=0, init=_init)

        async def one(i: int):
            async with pool.acquire() as c:
                return await append_audit(c, f"acteur {i}", "TEST_PARALLELE", {"i": i}, "OK", project_id="p1" if i % 2 else "p2")

        try:
            await asyncio.gather(*(one(i) for i in range(10)))
        finally:
            await pool.close()


    asyncio.run(go())
    chain = pg.journal()
    assert [e["index"] for e in chain] == list(range(start + 10))
    assert verify_chain(chain) == {"ok": True, "brokenAt": None}
    assert pg._run(journal_head) == {"count": start + 10, "head": chain[-1]["entry_hash"]}
    assert len(pg.journal("p1")) == 5
    assert len(pg._run(lambda c: read_journal(c, upto_index=3))) == 4


def test_tampering_is_detected_at_the_changed_entry(pg):
    tampered = [({**e, "actor": "falsifié"} if i == 4 else e) for i, e in enumerate(pg.journal())]
    assert verify_chain(tampered) == {"ok": False, "brokenAt": 4}


def test_in_a_rolled_back_transaction_the_entry_disappears_with_the_rest(pg):
    count = pg._run(journal_head)["count"]

    async def rolled_back(c):
        async with c.transaction():
            await append_audit(c, "x", "ANNULE", {}, "")
            raise RuntimeError("annulation")

    with pytest.raises(RuntimeError, match="annulation"):
        pg._run(rolled_back)
    assert pg._run(journal_head)["count"] == count
