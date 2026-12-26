"""
Word error rate of a read paragraph (IA.md § 6): both texts lower-cased, accents and punctuation
removed, spaces collapsed; WER = word-level Levenshtein distance / number of words of the paragraph.
"""

from __future__ import annotations

import unicodedata


def normalize_words(text: str) -> list[str]:
    t = unicodedata.normalize("NFD", text.lower())
    t = "".join(c for c in t if not unicodedata.category(c).startswith("M"))
    t = t.replace("’", " ").replace("'", " ")
    t = "".join(c if (unicodedata.category(c)[0] in "LN" or c.isspace()) else " " for c in t)
    return t.split()


def word_error_rate(reference: str, hypothesis: str) -> float:
    ref = normalize_words(reference)
    hyp = normalize_words(hypothesis)
    if not ref:
        return 1.0 if hyp else 0.0
    prev = list(range(len(hyp) + 1))
    for i in range(1, len(ref) + 1):
        cur = [i] + [0] * len(hyp)
        for j in range(1, len(hyp) + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (0 if ref[i - 1] == hyp[j - 1] else 1))
        prev = cur
    return prev[len(hyp)] / len(ref)
