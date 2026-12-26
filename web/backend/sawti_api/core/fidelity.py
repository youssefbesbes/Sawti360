"""
Fidelity checker (fidelity.ts): numbers and negations compared on both sides.
An empty list means nothing was detected, not that the translation is faithful.
"""

from __future__ import annotations

import re
from typing import Any

NUM = re.compile(r"\d+(?:[.,]\d+)?", re.ASCII)
# [^\W\d_] is « a letter » (\p{L}) in Python's Unicode regexes.
_L = r"[^\W\d_]"
NEG_FR = re.compile(rf"(^|(?!{_L}).)(?:(ne|pas|jamais|aucun|aucune|rien|sans)(?=$|(?!{_L}).)|n['’])", re.IGNORECASE | re.DOTALL)
NEG_SRC = re.compile(
    rf"(^|(?!{_L}).)(ma|mouch|mich|ne|pas|jamais)(?=$|(?!{_L}).)|(^|\s)(ما|مش|موش|لا)(?=\s|$|[،.!?])|[\u0600-\u06ff]+ش(\s|$|[،.!?])",
    re.IGNORECASE | re.DOTALL,
)


def _latin_digits(s: str) -> str:
    s = re.sub("[٠-٩]", lambda m: str(ord(m.group(0)) - 0x0660), s)
    return re.sub("[۰-۹]", lambda m: str(ord(m.group(0)) - 0x06F0), s)


def _nums(s: str) -> list[str]:
    return sorted(NUM.findall(_latin_digits(s)))


def check_fidelity(source: str, translation: str) -> list[dict[str, Any]]:
    alerts: list[dict[str, Any]] = []
    ns = _nums(source)
    nt = _nums(translation)
    # No digit in the derja but one in the French: the number was said in words, not changed.
    if ns and "|".join(ns) != "|".join(nt):
        alerts.append(
            {
                "type": "CHIFFRES",
                "message": f"Chiffres différents : {', '.join(ns) or 'aucun'} dans la source, {', '.join(nt) or 'aucun'} dans la traduction.",
                "source": ns,
                "target": nt,
            }
        )
    if bool(NEG_SRC.search(source)) != bool(NEG_FR.search(translation)):
        alerts.append({"type": "NEGATIONS", "message": "Négation présente d’un seul côté : le sens est peut-être inversé.", "source": [], "target": []})
    return alerts
