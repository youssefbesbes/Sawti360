"""GET /api/me and PATCH /api/me { name?, org? } → the connected account and its jetons."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Request
from pydantic import Field, field_validator

from ..accounts import initials_of, require_account
from ..auth import user_of
from ..db import connection
from ..errors import JSON, StrictModel, read_body

router = APIRouter()


class Patch(StrictModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    org: Optional[str] = Field(default=None, max_length=120)

    @field_validator("name", "org", mode="before")
    @classmethod
    def _trim(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v


@router.get("/me")
async def get_me(request: Request) -> JSON:
    async with connection() as conn:
        return JSON(await require_account(conn, user_of(request)))


@router.patch("/me")
async def patch_me(request: Request) -> JSON:
    body = await read_body(request, Patch)
    user = user_of(request)
    async with connection() as conn:
        await require_account(conn, user)
        if body.name is not None:
            await conn.execute("update public.accounts set name = $1, initials = $2 where id = $3::uuid", body.name, initials_of(body.name), user.id)
        if body.org is not None:
            await conn.execute("update public.accounts set org = $1 where id = $2::uuid", body.org, user.id)
        return JSON(await require_account(conn, user))
