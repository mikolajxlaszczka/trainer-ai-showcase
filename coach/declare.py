"""Parser deklaracji tygodnia, np. 'czw rower 3h, nd mecz, nie moge we wtorek'."""
from __future__ import annotations

import datetime as dt
import re
import unicodedata
from dataclasses import dataclass, field

DAY_PATTERNS = [
    (0, r"pon|poniedzialek|poniedzialku"),
    (1, r"wt|wto|wtorek|wtorku"),
    (2, r"sr|sro|sroda|srode|srody"),
    (3, r"czw|czwartek|czwartku"),
    (4, r"pt|piatek|piatku|piatke"),
    (5, r"sob|sobota|sobote|soboty"),
    (6, r"nd|ndz|niedz\w*"),
]
SPORTS = [("bike", "rower"), ("run", "bieg"), ("run", "biega"), ("football", "mecz"),
          ("football", "pilk"), ("gym", "silown"), ("gym", "silk"),
          ("surf", "surf"), ("swim", "plyw"), ("swim", "basen")]
BLOCK_WORDS = ("nie moge", "wolne", "bez ", "odpoczy", "zajety", "zajeta", "nie dam")
DEFAULT_MIN = {"bike": 90, "football": 90, "run": 40, "gym": 50, "surf": 120, "swim": 45}
DEFAULT_INTENSITY = {"bike": "moderate", "football": "hard", "run": "moderate", "gym": "moderate",
                     "surf": "moderate", "swim": "moderate"}


def normalize(text: str) -> str:
    text = text.lower().replace("ł", "l")
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c))


@dataclass
class Declaration:
    week_start: dt.date
    fixed: list = field(default_factory=list)  # list[planner.Fixed]
    blocked: set[dt.date] = field(default_factory=set)
    unparsed: list[str] = field(default_factory=list)


def _days(seg: str) -> list[int]:
    found = []
    for tok in re.findall(r"[a-z]+", seg):
        for idx, pat in DAY_PATTERNS:
            if re.fullmatch(pat, tok):
                found.append(idx)
    return sorted(set(found))


def _duration(seg: str) -> int | None:
    m = re.search(r"(\d+)\s*h\s*(\d+)", seg)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(h|godz\w*|min\w*)", seg)
    if not m:
        return None
    val = float(m.group(1).replace(",", "."))
    return round(val * 60) if m.group(2).startswith(("h", "godz")) else round(val)


def _has_sport(seg: str) -> bool:
    n = normalize(seg)
    return any(key in n for _, key in SPORTS)


def _segments(text: str) -> list[str]:
    out: list[str] = []
    for part in re.split(r"(?<!\d),|,(?!\d)|;|\n", text):
        pieces = re.split(r"\s+i\s+", part)
        # "czw rower i nd mecz": dzielimy tylko, gdy każda część ma własny sport
        out.extend(pieces if len(pieces) > 1 and all(_has_sport(x) for x in pieces) else [part])
    return out


def parse_declaration(text: str, week_start: dt.date) -> Declaration:
    from .planner import Fixed  # unikamy cyklicznego importu

    decl = Declaration(week_start)
    for raw in _segments(text):
        seg = normalize(raw).strip()
        if not seg:
            continue
        days = _days(seg)
        sport = next((s for s, key in SPORTS if key in seg), None)
        if not days:
            decl.unparsed.append(raw.strip())
            continue
        if sport is None:
            if any(w in seg for w in BLOCK_WORDS):
                decl.blocked.update(week_start + dt.timedelta(days=d) for d in days)
            else:
                decl.unparsed.append(raw.strip())
            continue
        minutes = _duration(seg) or DEFAULT_MIN[sport]
        intensity = DEFAULT_INTENSITY[sport]
        if re.search(r"lekk|spokojn|luzn|easy", seg):
            intensity = "easy"
        elif re.search(r"mocn|ciezk|interwa|tempo", seg):
            intensity = "hard"
        for d in days:
            decl.fixed.append(Fixed(week_start + dt.timedelta(days=d), sport, minutes, intensity))
    return decl
