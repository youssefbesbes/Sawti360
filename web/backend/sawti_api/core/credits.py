"""Jetons: 1 jeton per synthesized character; the voice owner receives 70 % (credits.ts)."""

from __future__ import annotations

import math

PLANS: dict[str, dict[str, object]] = {
    "gratuit": {"name": "Gratuit", "monthly": 10_000, "blurb": "Pour découvrir le parcours sur un extrait."},
    "createur": {"name": "Créateur", "monthly": 100_000, "blurb": "Courts-métrages, vidéos YouTube, podcasts."},
    "studio": {"name": "Studio", "monthly": 500_000, "blurb": "Longs-métrages et séries, plusieurs projets."},
}

JETONS_PER_CHAR = 1
OWNER_SHARE = 0.7


def monthly(plan: str) -> int:
    return int(PLANS[plan]["monthly"])  # type: ignore[call-overload]


def cost_of(text: str) -> int:
    return max(1, len(text.strip())) * JETONS_PER_CHAR


def split(cost: int, owner_share: float) -> dict[str, int]:
    owner = math.floor(cost * owner_share)
    return {"owner": owner, "platform": cost - owner}


def fmt(n: int | float) -> str:
    """Intl.NumberFormat("fr-FR"): thousands separated by a narrow no-break space."""
    if isinstance(n, float) and not n.is_integer():
        whole, frac = f"{n:.3f}".rstrip("0").split(".")
        return f"{int(whole):,}".replace(",", "\u202f") + "," + frac
    return f"{int(n):,}".replace(",", "\u202f")
