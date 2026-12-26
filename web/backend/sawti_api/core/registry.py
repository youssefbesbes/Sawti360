"""Fictional demo accounts and the paragraphs read aloud for a Voice Passport (src/mock/registry.ts)."""

from __future__ import annotations

DEMO_ACCOUNTS: list[dict[str, str]] = [
    {"id": "nour", "name": "Nour Films", "email": "nour@exemple.tn", "org": "Studio de création · Tunis", "initials": "NF"},
    {"id": "lina", "name": "Lina M.", "email": "lina@exemple.tn", "org": "Comédienne · propriétaire vocale", "initials": "LM"},
]

PARAGRAPHS = [
    "Ce matin, le vent venait de la mer et portait l’odeur du jasmin jusqu’à la place. J’ai pris le temps d’écouter la ville se réveiller, les volets qui s’ouvrent, les premiers cafés, et je me suis dit que chaque voix raconte un peu de l’endroit d’où elle vient.",
    "Il y a des histoires qu’on ne raconte qu’une fois, à voix basse, à ceux qu’on aime. Je prête ma voix aujourd’hui pour que d’autres histoires voyagent, à condition qu’on me demande toujours mon accord avant de l’utiliser.",
    "Le train de dix-huit heures longeait la côte, et par la fenêtre on voyait les barques rentrer au port. Ma grand-mère disait que la patience est un voyage qui ne coûte rien, mais qui mène toujours quelque part.",
]


def paragraph_for(seed: str) -> str:
    """Same paragraph as the browser shows for this seed (account id or consent id)."""
    h = 0
    for ch in seed:
        cp = ord(ch)
        unit = cp if cp < 0x10000 else 0xD800 + ((cp - 0x10000) >> 10)
        h = (h * 33 + unit) & 0xFFFFFFFF
    return PARAGRAPHS[h % len(PARAGRAPHS)]


def demo_account(key: str) -> dict[str, str] | None:
    return next((a for a in DEMO_ACCOUNTS if a["id"] == key), None)
