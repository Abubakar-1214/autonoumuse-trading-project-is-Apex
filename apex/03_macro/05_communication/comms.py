"""Central-bank communication: what changed in the text, with the sentence attached.

Contract: apex/03_macro/05_communication/CONTEXT.md

The research's failure mode is labelling wording "hawkish" without context. A
sentence like "inflation remains high" is not hawkish on its own; it is hawkish
relative to the previous statement, which said "inflation is easing". So the output
here is a **diff first**, a theme tag second, and a label only when the two agree.

    decision      what was actually done, quoted from the text
    diff          sentences added, removed or reworded against the previous statement
    themes        counts per theme with the sentence that justifies each one
    cross_check   does the stated action match what the policy-rate series did?

That last check is not decoration. On this capture the December statement says rates
were raised 25bp while the ECB rate series shows the deposit rate flat at 2.50%
through 19 December. One of the two is wrong, and a system that silently picks
either one is lying to its owner.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

RAISE = "raise"
CUT = "cut"
HOLD = "hold"
UNKNOWN = "unknown"

CONFLICT = "conflict"
CONSISTENT = "consistent"
UNCHECKED = "unchecked"
UNREADABLE = "unreadable"

THEMES = {
    "inflation": ("inflation", "hicp", "prices", "price stability"),
    "growth": ("growth", "activity", "output", "gdp", "economy"),
    "labour": ("unemployment", "labour", "employment", "wages"),
    "energy": ("energy", "oil", "gas", "electricity"),
    "policy": ("interest rate", "interest rates", "monetary policy", "policy rate"),
    "risks": ("risk", "uncertainty", "uncertain", "volatile"),
    "fiscal": ("fiscal", "budget", "debt", "deficit"),
    "currency": ("exchange rate", "euro", "currency"),
}

HAWKISH_HINTS = ("raise", "tightening", "persistent", "higher for longer", "vigilant")
DOVISH_HINTS = ("cut", "easing", "lower", "support", "accommodative")


@dataclass(frozen=True)
class CommsSpec:
    similarity_floor: float = 0.5
    max_quotes_per_theme: int = 3
    truncated_at_bytes: int = 10000

    def to_dict(self):
        return {
            "similarity_floor": self.similarity_floor,
            "max_quotes_per_theme": self.max_quotes_per_theme,
            "truncated_at_bytes": self.truncated_at_bytes,
        }


def clean(text):
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text or "")
    text = re.sub(r"[#*_>`]", " ", text)
    return re.sub(r"[ \t]+", " ", text)


def sentences(text):
    """Sentence-ish units, long enough to carry a claim."""
    body = clean(text)
    parts = re.split(r"(?<=[.!?])\s+", body)
    return [part.strip() for part in parts if len(part.strip()) > 30]


def decision(text):
    """What the council actually did, with the sentence it said it in."""
    for sentence in sentences(text):
        lowered = sentence.lower()
        if "decided" not in lowered and "decision" not in lowered:
            continue
        match = re.search(r"(raise|cut|lower|keep|leave)[^.]*?(\d+)\s*basis point", lowered)
        bps = int(match.group(2)) if match else None
        if "raise" in lowered:
            action = RAISE
        elif "cut" in lowered or "lower" in lowered:
            action = CUT
        elif "keep" in lowered or "leave" in lowered or "unchanged" in lowered:
            action = HOLD
        else:
            action = UNKNOWN
        return {"action": action, "basis_points": bps, "quote": sentence}
    return {"action": UNKNOWN, "basis_points": None, "quote": None}


def themes(text, spec=None):
    """Theme counts with the sentences that justify them. No label without a quote."""
    spec = spec or CommsSpec()
    found = {}
    for sentence in sentences(text):
        lowered = sentence.lower()
        for theme, keywords in THEMES.items():
            if any(keyword in lowered for keyword in keywords):
                bucket = found.setdefault(theme, {"theme": theme, "count": 0, "quotes": []})
                bucket["count"] += 1
                if len(bucket["quotes"]) < spec.max_quotes_per_theme:
                    bucket["quotes"].append(sentence)
    return found


def _tokens(sentence):
    return {word for word in re.findall(r"[a-z]+", sentence.lower()) if len(word) > 3}


def _similarity(left, right):
    a, b = _tokens(left), _tokens(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def diff(previous, current, spec=None):
    """Sentences added, dropped and reworded between two statements."""
    spec = spec or CommsSpec()
    old = sentences(previous)
    new = sentences(current)

    added, reworded = [], []
    matched_old = set()
    for sentence in new:
        best_index, best_score = None, 0.0
        for index, prior in enumerate(old):
            # One-to-one: a repeated sentence must not consume the same old sentence
            # twice, or the duplicate is reported as a removal that never happened.
            if index in matched_old:
                continue
            score = _similarity(sentence, prior)
            if score > best_score:
                best_index, best_score = index, score
        if best_score >= 0.9:
            matched_old.add(best_index)
        elif best_score >= spec.similarity_floor:
            matched_old.add(best_index)
            reworded.append({"was": old[best_index], "now": sentence, "similarity": round(best_score, 2)})
        else:
            added.append(sentence)

    removed = [sentence for index, sentence in enumerate(old) if index not in matched_old]
    matched = len(new) - len(added) - len(reworded)
    return {
        "previous_sentences": len(old),
        "current_sentences": len(new),
        "matched_sentences": matched,
        "matched_share": round(matched / max(1, len(new)), 3),
        "added": added,
        "removed": removed,
        "reworded": reworded,
        "change_score": round((len(added) + len(removed) + len(reworded)) / max(1, len(new)), 3),
    }


def tone(text):
    """A count of direction words, never a label on its own."""
    body = clean(text).lower()
    hawkish = sum(body.count(word) for word in HAWKISH_HINTS)
    dovish = sum(body.count(word) for word in DOVISH_HINTS)
    if hawkish > dovish * 1.5:
        lean = "hawkish_words"
    elif dovish > hawkish * 1.5:
        lean = "dovish_words"
    else:
        lean = "balanced_words"
    return {
        "hawkish_hits": hawkish,
        "dovish_hits": dovish,
        "lean": lean,
        "is_a_label": False,
        "caveat": "word counts are not a stance; the diff against the previous statement is",
    }


def cross_check(stated_action, rate_change):
    """Does the text and the rate series agree about what happened?"""
    if stated_action in (UNKNOWN, None) or rate_change is None:
        return {"status": UNREADABLE, "reason": "one side of the comparison is missing"}
    moved_up = rate_change > 0
    moved_down = rate_change < 0
    agrees = (
        (stated_action == RAISE and moved_up)
        or (stated_action == CUT and moved_down)
        or (stated_action == HOLD and not moved_up and not moved_down)
    )
    if agrees:
        return {"status": CONSISTENT, "stated": stated_action, "rate_change_bps": rate_change}
    return {
        "status": CONFLICT,
        "stated": stated_action,
        "rate_change_bps": rate_change,
        "reason": (
            f"the statement says {stated_action!r} while the rate series moved "
            f"{rate_change:+.2f} points over the window; one of the two is wrong and the "
            "conflict is reported, not resolved by preferring either"
        ),
    }


def run(previous_text, current_text, as_of, rate_change=None, spec=None):
    spec = spec or CommsSpec()
    previous_decision = decision(previous_text)
    current_decision = decision(current_text)

    # Two pages can both be "the statement" and still not be like-for-like: one may
    # carry the Q&A transcript and the other only the opening remarks. A diff across
    # those measures page structure, not a change in policy language.
    changed = diff(previous_text, current_text, spec)
    comparable = changed["matched_share"] >= 0.3
    comparability_reason = (
        "documents share enough sentences to be compared"
        if comparable
        else (
            f"only {changed['matched_share']:.0%} of sentences appear in both captures; "
            "the pages differ in structure (one likely includes the Q&A), so the diff "
            "describes the documents more than the policy"
        )
    )

    return {
        "as_of": str(as_of)[:10],
        "decision": current_decision,
        "previous_decision": previous_decision,
        "diff": changed,
        "themes": themes(current_text, spec),
        "previous_themes": themes(previous_text, spec),
        "tone": tone(current_text),
        "cross_check": cross_check(current_decision["action"], rate_change),
        "documents": {
            "current_bytes": len(current_text or ""),
            "previous_bytes": len(previous_text or ""),
            "truncated_at_bytes": spec.truncated_at_bytes,
            "comparable": comparable,
            "comparability_reason": comparability_reason,
            "note": "captures are truncated at the fetch limit, so the diff covers the opening statement only",
        },
        "limits": {
            "truncation": "the Q&A section is longer than the capture; it is not diffed here",
            "one_voice": "the statement is the official line, not every governor's view",
            "label_danger": "hawkish/dovish labels require the diff and the decision, not word counts",
        },
        "note": (
            "the diff against the previous statement carries the meaning; theme counts and "
            "word counts are supporting evidence with their sentences attached"
        ),
    }
