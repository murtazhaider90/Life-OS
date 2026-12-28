"""Does the cited passage actually say this?

A lexical check, chosen because it runs offline and its failures are explainable. It is
strict about numbers, which is where a wrong engineering answer does most damage.
"""
from __future__ import annotations

import re

_STOP = set("a an and are as at be been but by can could does for from had has have if in into is it its may more must not of on or "
            "since so such than that the their then there these they this those to was we were when where which while will with would "
            "therefore hence thus because also however about source sources according".split())


def _stem(w: str) -> str:
    for end in ("ations", "ation", "ingly", "ments", "ment", "ing", "ies", "ed", "es", "ly", "s"):
        if w.endswith(end) and len(w) - len(end) >= 4:
            return w[:-len(end)]
    return w


def _terms(text: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[a-z][a-z\-]{2,}", text.casefold()) if w not in _STOP}


def _numbers(text: str) -> set[str]:
    out = set()
    for n in re.findall(r"(?<![\w.])\d+(?:[.,]\d+)*", text):
        try:
            out.add(f"{float(n.replace(',', '')):g}")
        except ValueError:
            out.add(n)
    return out


def check_claims(answer: str, sources: list[dict]) -> list[dict]:
    by_id = {s["source_id"]: s["content"] for s in sources}
    claims, general = [], False
    for sentence in re.split(r"(?<=[.!?])\s+(?!\[S)|\n+", answer):
        sentence = sentence.strip()
        if len(sentence) < 15:
            continue
        if re.search(r"general (?:model |engineering )?knowledge", sentence, re.I):
            general = True
        ids = re.findall(r"\[(S\d+)\]", sentence)
        plain = re.sub(r"\[S\d+\]", "", sentence)
        if not ids:
            # Headings and questions make no claim; anything else is openly uncited.
            if not plain.endswith((":", "?")) and not plain.startswith("#"):
                claims.append({"text": plain.strip(), "sources": [], "support": "general_knowledge" if general else "uncited"})
            continue
        passage = " ".join(by_id.get(i, "") for i in ids)
        want, have = _terms(plain), _terms(passage)
        overlap = len(want & have) / len(want) if want else 1.0
        missing = sorted(_numbers(plain) - _numbers(passage))
        support = ("number_not_in_source" if missing else "supported" if overlap >= 0.5 else "weak" if overlap >= 0.25 else "unsupported")
        claims.append({"text": plain.strip(), "sources": ids, "support": support, "overlap": round(overlap, 2), "missing_numbers": missing})
    return claims
