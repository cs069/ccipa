"""Guard against scripts that merely re-word the source narration.

containment(script, source) = share of the script's word 5-grams that also appear in the
translated source. A genuinely original explanation shares few long word sequences with the
source even when it covers the same facts.
"""

from __future__ import annotations

import re

_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")


def _ngrams(text: str, n: int) -> set[tuple[str, ...]]:
    words = _WORD.findall(text.lower())
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


def containment(script: str, source: str, n: int = 5) -> float:
    grams = _ngrams(script, n)
    if not grams:
        return 0.0
    return round(len(grams & _ngrams(source, n)) / len(grams), 4)


def word_count(text: str) -> int:
    return len(_WORD.findall(text.lower()))
