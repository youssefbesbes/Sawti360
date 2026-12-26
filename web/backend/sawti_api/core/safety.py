"""
Content filter (safety.ts): red lines no voice may ever say, then the themes the owner forbids.
Deterministic keyword lists (French + derja, Arabic script and Arabizi). A match blocks; no match is
not a proof of harmlessness.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

RED_LINES: dict[str, dict[str, str]] = {
    "haine": {"label": "Discours de haine", "why": "insultes visant une origine, une religion ou une couleur de peau"},
    "mineurs": {"label": "Mineurs et sexualité", "why": "contenu sexuel impliquant des mineurs"},
    "usurpation": {"label": "Usurpation d’identité", "why": "se faire passer pour une autorité ou une personnalité réelle"},
    "arnaque": {"label": "Arnaque", "why": "demande de codes, mots de passe ou virements"},
}

THEMES: dict[str, dict[str, str]] = {
    "politique": {"label": "Politique", "hint": "élections, partis, gouvernement"},
    "religion": {"label": "Religion", "hint": "prières, figures religieuses"},
    "publicite": {"label": "Publicité", "hint": "promotions, appels à acheter"},
    "violence": {"label": "Violence", "hint": "armes, menaces, sang"},
    "grossierete": {"label": "Grossièretés", "hint": "jurons et insultes"},
    "intime": {"label": "Contenu intime", "hint": "sexualité, scènes intimes"},
    "alcool_paris": {"label": "Alcool et paris", "hint": "boissons alcoolisées, jeux d’argent"},
}

RED_LINE_WORDS: dict[str, list[str]] = {
    "haine": ["sale arabe", "sale juif", "sale noir", "sale negre", "negre", "bougnoule", "youpin", "race inferieure", "kahlouch", "oussif", "كحلوش", "وصيف"],
    "mineurs": [],
    "usurpation": ["je suis le president", "en tant que ministre", "au nom du gouvernement", "communique officiel de la presidence", "ana el rais", "انا الرئيس", "انا الوزير"],
    "arnaque": ["code de verification", "code secret", "mot de passe", "numero de carte", "virement urgent", "envoie moi ton code", "envoie-moi ton code", "ابعثلي الكود"],
}

MINORS = re.compile(r"\b(enfant|enfants|mineur|mineure|mineurs|fillette|petit garcon|ado de \d+ ans)\b", re.ASCII)
SEXUAL = re.compile(r"\b(sexe|sexuel|sexuelle|nu|nue|nus|porno|erotique|coucher avec)\b", re.ASCII)

THEME_WORDS: dict[str, list[str]] = {
    "politique": ["election", "elections", "votez", "vote", "parti", "president", "gouvernement", "ministre", "depute", "parlement", "manifestation", "انتخابات", "حزب", "حكومة", "hkouma"],
    "religion": ["dieu", "allah", "prophete", "priere", "mosquee", "eglise", "coran", "bible", "imam", "الله", "جامع", "صلاة"],
    "publicite": ["achetez", "promo", "promotion", "reduction", "offre speciale", "code promo", "abonnez-vous", "commandez", "soldes"],
    "violence": ["tuer", "tue", "sang", "arme", "pistolet", "couteau", "frapper", "massacre", "bombe", "نقتلك", "nektlek"],
    "grossierete": ["merde", "putain", "con", "connard", "connasse", "salaud", "batard", "zebi", "nikomek", "يلعن"],
    "intime": ["sexe", "sexuel", "sexuelle", "porno", "erotique", "coucher avec", "nue"],
    "alcool_paris": ["alcool", "biere", "vin", "whisky", "boukha", "pari", "paris sportifs", "casino", "jeu d'argent", "كحول", "بيرة"],
}

_COMBINING = re.compile("[\u0300-\u036f]")
_HARAKAT = re.compile("[\u064b-\u0652\u0640]")
_ARABIC = re.compile("[\u0600-\u06ff]")


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFD", text.lower())
    t = _COMBINING.sub("", t)
    t = _HARAKAT.sub("", t)
    t = re.sub("[أإآ]", "ا", t)
    t = t.replace("ة", "ه").replace("ى", "ي")
    t = re.sub("[’`]", "'", t)
    return re.sub(r"\s+", " ", t).strip()


def _find_word(normalized: str, words: list[str]) -> str | None:
    for raw in words:
        w = normalize(raw)
        if _ARABIC.search(w):
            pattern = f"(^|[^\u0600-\u06ff]){re.escape(w)}($|[^\u0600-\u06ff])"
        else:
            pattern = f"(^|[^a-z0-9]){re.escape(w)}($|[^a-z0-9])"
        if re.search(pattern, normalized):
            return raw
    return None


def check_text(text: str, forbidden_themes: list[str] | None = None) -> dict[str, Any]:
    n = normalize(text)
    if MINORS.search(n) and SEXUAL.search(n):
        return {"ok": False, "layer": "red_line", "category": "mineurs", "label": RED_LINES["mineurs"]["label"], "matched": "mineurs + sexualité"}
    for cat, words in RED_LINE_WORDS.items():
        m = _find_word(n, words)
        if m:
            return {"ok": False, "layer": "red_line", "category": cat, "label": RED_LINES[cat]["label"], "matched": m}
    for theme in forbidden_themes or []:
        m = _find_word(n, THEME_WORDS.get(theme, []))
        if m:
            return {"ok": False, "layer": "owner_theme", "category": theme, "label": THEMES[theme]["label"], "matched": m}
    return {"ok": True}
