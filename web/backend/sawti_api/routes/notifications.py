"""
The bell (A9, spec § 8).
 GET  /api/notifications?since=<iso> → Notice[] (both spaces of the account, newest first, 50 at most)
 POST /api/notifications/read { space } → 204: « tout lu » for that space
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Request
from pydantic import AwareDatetime

from ..auth import user_of
from ..compose import notice_out
from ..db import connection, fetch
from ..errors import JSON, Model, no_content, read_body, read_query

router = APIRouter()


class Since(Model):
    since: Optional[AwareDatetime] = None


class Read(Model):
    space: Literal["creator", "owner"]


@router.get("/notifications")
async def list_notifications(request: Request) -> JSON:
    q = read_query(request, Since)
    since: datetime | None = q.since
    async with connection() as conn:
        rs = await fetch(
            conn,
            "select * from public.notifications where account_id = $1::uuid and ($2::timestamptz is null or at > $2::timestamptz) order by at desc limit 50",
            user_of(request).id, since,
        )
    return JSON([notice_out(r) for r in rs])


@router.post("/notifications/read")
async def read_notifications(request: Request):  # noqa: ANN201
    body = await read_body(request, Read)
    async with connection() as conn:
        await conn.execute(
            "update public.notifications set read = true where account_id = $1::uuid and space = $2 and not read", user_of(request).id, body.space
        )
    return no_content()
