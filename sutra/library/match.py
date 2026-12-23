"""Is a stored item close to a goal? Plain word overlap, without an LLM.

A goal and an item are close when most of the meaningful words of the shorter one are in the other. Words that say
only what form the result has (app, website, report, python) count for little: "a website for a bakery" is not close
to "a website for a law firm". A weak match is worse than none, so the bar is high and nothing is returned below it.
"""

from __future__ import annotations

import re
from functools import lru_cache

CLOSE = 0.6  # share of the shorter text's weight that must be shared
GENERIC_WEIGHT = 0.4
HEAD_CHARS = 200  # a long goal usually says what it wants first

_STOP = frozenset("""
a about above after all also an and any are as at be been before but by can could do does each every for from get give
has have how i if in into is it its just let like make me more most must my need no not of on one only or other our out
over per please should so some such than that the their them then there these they this those through to two up us use
used using very want was we well what when where which who will with without would within you your help simple small basic good nice great new short quick complete full
budget policy limits constraints request requested requirements organisation sutra
""".split())
_VERBS = "build create make write develop produce generate implement transform turn"  # in any form: maker, writing
_GENERIC_WORDS = """
app apps application website web site page pages game tool program script code software python javascript typescript
html css react node file files data document report list table user users project system design online local single
interactive responsive modern summary output result text browser server command line api test tests
"""
_WORD = re.compile(r"[^\W_]+")
_SUFFIXES = ("izations", "ization", "ations", "ation", "sions", "sion", "tions", "tion", "ings", "ing", "ers", "er",
             "ors", "or", "ed", "es", "s", "e")


def stem(word: str) -> str:
    """Rough on purpose: it only has to give converts, converting and converter the same key."""
    if word.isascii() and not word.isdigit():
        for suffix in _SUFFIXES:
            if word.endswith(suffix) and len(word) - len(suffix) >= 3:
                word = word[: -len(suffix)]
                break
        if len(word) > 3 and word[-1] == word[-2]:
            word = word[:-1]
        if len(word) > 3 and word[-1] == "y":
            word = word[:-1] + "i"
    return word


_VERB_STEMS = frozenset(stem(v) for v in _VERBS.split())


@lru_cache(maxsize=2000)
def words(text: str) -> dict[str, str]:
    """The meaningful words of a text: stem -> the word as written (lower case)."""
    out: dict[str, str] = {}
    for w in _WORD.findall(text.lower()):
        if w not in _STOP and stem(w) not in _VERB_STEMS and (len(w) > 1 or not w.isascii()):
            out.setdefault(stem(w), w)
    return out


_GENERIC = frozenset(words(_GENERIC_WORDS))


def _weight(key: str) -> float:
    return GENERIC_WEIGHT if key in _GENERIC or key.isdigit() else 1.0


def similarity(a: str, b: str) -> tuple[float, list[str]]:
    """(0 to 1, the shared words). 0 when they share no word that says what the work is about."""
    wa, wb = words(a), words(b)
    shared = [k for k in wa if k in wb]
    if not any(_weight(k) == 1.0 for k in shared) or (len(shared) < 2 and wa.keys() != wb.keys()):
        return 0.0, []
    least = min(sum(map(_weight, wa)), sum(map(_weight, wb)))
    shared.sort(key=lambda k: -_weight(k))
    return sum(map(_weight, shared)) / least, [wa[k] for k in shared]


def closeness(goal: str, summary: str, item) -> tuple[float, str]:
    """How close an item is to a new goal, and why in a few words."""
    pairs = [("goal", goal, item.goal), ("goal", goal[:HEAD_CHARS], item.goal[:HEAD_CHARS]),
             ("purpose", summary, item.summary)]
    if item.kind == "artifact":  # a part of an earlier, different project can be just what is needed
        pairs.append(("item", goal, f"{item.title} {item.what}"))
    best, why = 0.0, ""
    for what, a, b in pairs:
        score, shared = similarity(a, b)
        if score > best:
            about = {"goal": "its goal", "purpose": "its purpose", "item": "what it is"}[what]
            best, why = score, f"{about} also has: {', '.join(shared[:6])}"
    return best, why
