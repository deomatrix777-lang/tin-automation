"""The IRD's own lists, read from the live registration form with
`python -m app.ird learn` (files in app/ird/knowledge/).

Customers choose from these on WhatsApp, so what they pick is exactly what the
IRD form offers and the automation never has to guess a spelling.
"""

import json
import math
import re
from functools import lru_cache
from pathlib import Path

KNOWLEDGE = Path(__file__).resolve().parent.parent / "ird" / "knowledge"


@lru_cache
def _load(name: str):
    return json.loads((KNOWLEDGE / name).read_text())


def places() -> dict[str, dict[str, dict[str, list[str]]]]:
    """province → district → divisional secretariat → Grama Niladhari divisions."""
    return _load("places.json")


def districts() -> tuple[str, ...]:
    return tuple(sorted(d for districts in places().values() for d in districts))


def province_of(district: str | None) -> str | None:
    return next((p for p, ds in places().items() if district in ds), None)


def ds_divisions(district: str | None) -> tuple[str, ...]:
    province = province_of(district)
    return tuple(places()[province][district]) if province else ()


def gn_divisions(district: str | None, ds: str | None) -> tuple[str, ...]:
    province = province_of(district)
    if not province or ds not in places()[province][district]:
        return ()
    return tuple(places()[province][district][ds] or ())


def business_activities() -> tuple[str, ...]:
    """Texts like "471100 RETAIL SALE IN NON-SPECIALIZED STORES ..." (code + name)."""
    return tuple(a["text"] for a in _load("business_activities.json")["activities"])


def salutations() -> tuple[str, ...]:
    return tuple(_load("salutations.json")["salutations"])


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


STOP_WORDS = {"of", "and", "the", "for", "in", "a", "an", "to", "my", "we", "is", "sale", "business"}


def _matches(word: str, tokens: list[str]) -> bool:
    # "shop" finds "shops", "buildings" finds "building"; "hardware" does not find "hard".
    return any(t.startswith(word) or (word.startswith(t) and len(word) - len(t) <= 2 and len(t) >= 4)
               for t in tokens)


def search(options: tuple[str, ...], query: str, limit: int = 8) -> list[str]:
    """Options matching the query's words, rarer words counting more. The
    customer picks from the list; nothing is chosen for them."""
    words = [w for w in _norm(query).split() if len(w) > 1 and w not in STOP_WORDS]
    if not words:
        return []
    token_lists = [_norm(o).split() for o in options]
    n = len(options)
    weight = {w: math.log((n + 1) / (1 + sum(1 for t in token_lists if _matches(w, t)))) + 0.1 for w in words}
    scored = []
    for option, tokens in zip(options, token_lists):
        found = [w for w in words if _matches(w, tokens)]
        if found:
            scored.append((len(found) == len(words), sum(weight[w] for w in found), -len(option), option))
    scored.sort(reverse=True)
    return [s[3] for s in scored[:limit]]
