"""
Notifications (spec § 8): written by the routes at the moment of the event, for the right account and
the right space (creator or voice owner). The browser reads them with the bootstrap and GET /api/notifications.
"""

from __future__ import annotations

from .db import Conn


async def notify(conn: Conn, account_id: str | None, space: str, tone: str, title: str, body: str, link: str | None = None) -> None:
    """Writes the notification; nothing for a fictional profile without account."""
    if not account_id:
        return
    await conn.execute(
        "insert into public.notifications (account_id, space, tone, title, body, link) values ($1::uuid, $2, $3, $4, $5, $6)",
        account_id, space, tone, title, body, link,
    )
