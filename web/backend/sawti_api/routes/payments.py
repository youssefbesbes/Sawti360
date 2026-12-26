"""
POST /api/payments — the payment journey is kept, without any real money:
 - { kind: "licence", requestId, simulateFailure? }: confirmed at once (method prototype_gratuit, 0 DT charged);
 - { kind: "jetons", plan }: the plan changes and its monthly jetons are credited at once.
"""

from __future__ import annotations

from typing import Any, Literal, Optional, Union

from fastapi import APIRouter, Request
from pydantic import Field, TypeAdapter

from ..accounts import require_account
from ..audit_log import append_audit
from ..auth import user_of
from ..compose import iso, num, request_out
from ..core.credits import PLANS, fmt, monthly
from ..db import connection, fetchrow
from ..errors import JSON, Model, conflict, forbidden, not_found, read_json
from ..errors import validate as _validate  # noqa: F401
from ..ledger import add_entry, balance_of
from ..notify import notify
from .licences import settle_expiry

router = APIRouter()


class LicencePay(Model):
    kind: Literal["licence"]
    requestId: str = Field(min_length=1, max_length=40)
    simulateFailure: Optional[bool] = None


class JetonsPay(Model):
    kind: Literal["jetons"]
    plan: Literal["gratuit", "createur", "studio"]


_BODY = TypeAdapter(Union[LicencePay, JetonsPay])


def payment_out(p: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": p["id"], "kind": p["kind"], "requestId": p.get("request_id"), "plan": p.get("plan"), "amount": num(p["amount_dt"]), "charged": 0,
        "tokens": p["tokens"], "status": p["status"], "method": p["method"], "at": iso(p["created_at"]),
    }


@router.post("/payments")
async def pay(request: Request) -> JSON:
    from pydantic import ValidationError

    from ..errors import bad_request, describe_issues

    try:
        body = _BODY.validate_python(await read_json(request), strict=True)
    except ValidationError as e:
        raise bad_request(describe_issues(e)) from None
    user = user_of(request)
    async with connection() as conn:
        me = await require_account(conn, user)

        if isinstance(body, JetonsPay):
            plan = PLANS[body.plan]
            tokens = monthly(body.plan)
            async with conn.transaction():
                await conn.execute("update public.accounts set plan = $1 where id = $2::uuid", body.plan, user.id)
                await add_entry(conn, user.id, tokens, "achat_prototype", body.plan)
                p = await fetchrow(
                    conn,
                    """insert into public.payments (account_id, kind, plan, amount_dt, tokens, status, method)
                       values ($1::uuid, 'jetons', $2, 0, $3, 'confirme', 'prototype_gratuit') returning *""",
                    user.id, body.plan, tokens,
                )
                await append_audit(conn, me["name"], "PAIEMENT_CONFIRME", {"offre": body.plan, "jetons": tokens, "debite_dt": 0, "methode": "prototype_gratuit"},
                                   "CONFIRME", account_id=user.id)
                await notify(conn, user.id, "creator", "ok", f"Offre {plan['name']} : {fmt(tokens)} jetons crédités",
                             "Prototype : aucun argent réel, 0 DT débité.", "/paiements")
            return JSON({"payment": payment_out(p or {}), "balance": await balance_of(conn, user.id), "plan": body.plan})

        async with conn.transaction():
            found = await fetchrow(conn, "select * from public.license_requests where id = $1 for update", body.requestId)
            if not found:
                raise not_found("Demande introuvable.")
            if found["creator_account_id"] != user.id:
                raise forbidden("Cette demande n’a pas été envoyée par votre compte.")
            row = await settle_expiry(conn, found)
            amount = num(row["price"])
            if row["status"] != "acceptee":
                raise conflict("CONFLIT", "La licence doit d’abord être acceptée par le titulaire.")
            if amount <= 0:
                raise conflict("CONFLIT", "Licence gratuite : aucun paiement n’est nécessaire.")
            if row.get("payment") == "confirme":
                raise conflict("DEJA_DECIDE", "Cette licence est déjà payée.")
            ok = not body.simulateFailure
            req = await fetchrow(conn, "update public.license_requests set payment = $2, payment_at = now() where id = $1 returning *",
                                 row["id"], "confirme" if ok else "echoue")
            p = await fetchrow(
                conn,
                """insert into public.payments (account_id, kind, request_id, amount_dt, tokens, status, method)
                   values ($1::uuid, 'licence', $2, $3, 0, $4, 'prototype_gratuit') returning *""",
                user.id, row["id"], amount, "confirme" if ok else "echoue",
            )
            await append_audit(conn, me["name"], "PAIEMENT_CONFIRME" if ok else "PAIEMENT_ECHOUE",
                               {"demande": row["id"], "montant": amount, "debite_dt": 0, "methode": "prototype_gratuit"},
                               "CONFIRME" if ok else "ECHOUE", project_id=row["project_id"], account_id=user.id)
            await notify(conn, user.id, "creator", "ok" if ok else "red",
                         "Paiement confirmé · 0 DT débité (prototype)" if ok else "Paiement échoué (simulation de la démo)",
                         f"{row['project_title']} · {row['character_name']} · {amount} DT", "/paiements")
            if ok:
                await notify(conn, row.get("owner_account_id"), "owner", "ok", "Licence payée",
                             f"{row['creator_name']} · {row['project_title']} · {amount} DT (prototype : aucun argent réel).", "/proprietaire/revenus")
        return JSON({"payment": payment_out(p or {}), "balance": await balance_of(conn, user.id), "request": request_out(req or row)})
