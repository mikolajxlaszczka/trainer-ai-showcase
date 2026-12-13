"""Tygodniowy przegląd: plan vs wykonanie (reguły, bez AI)."""
from __future__ import annotations

import datetime as dt

from .config import Profile
from .load import Activity, activity_load
from .render import SPORT_PL


def week_acts(acts: list[Activity], monday: dt.date) -> list[Activity]:
    return [a for a in acts if monday <= a.start.date() < monday + dt.timedelta(days=7)]


def matched(planned: list[dict], acts: list[Activity]) -> dict[str, tuple[int, int]]:
    """sport -> (zrobione, zaplanowane). Inny dzień też się liczy, każda aktywność tylko raz."""
    out: dict[str, tuple[int, int]] = {}
    for sport in dict.fromkeys(e["sport"] for e in planned):
        n = sum(e["sport"] == sport for e in planned)
        out[sport] = (min(n, sum(a.sport == sport for a in acts)), n)
    return out


def completion(planned: list[dict], acts: list[Activity]) -> float | None:
    counts = matched(planned, acts)
    total = sum(n for _, n in counts.values())
    return sum(d for d, _ in counts.values()) / total if total else None


def weekly_review(planned: list[dict], acts: list[Activity], wellness_days: dict, monday: dt.date,
                  p: Profile) -> str | None:
    this, prev = week_acts(acts, monday), week_acts(acts, monday - dt.timedelta(days=7))
    if not planned and not this:
        return None
    lines = [f"📈 Przegląd tygodnia od {monday:%d.%m}"]
    ratio = completion(planned, this)
    if ratio is not None:
        counts = matched(planned, this)
        lines.append(f"Z planu zrobione: {sum(d for d, _ in counts.values())} z {sum(n for _, n in counts.values())}")
        lines += [f"• {SPORT_PL.get(s, s)}: {d}/{n}" for s, (d, n) in counts.items()]
    minutes = sum(a.duration_min for a in this)
    load = sum(activity_load(a, p) for a in this)
    before = sum(activity_load(a, p) for a in prev)
    lines.append(f"Łącznie: {len(this)} aktywności, {minutes / 60:.1f} h, obciążenie {load:.0f} "
                 f"(tydzień wcześniej {before:.0f})")
    nights = [wellness_days.get((monday + dt.timedelta(days=i)).isoformat(), {}).get("sleep_h") for i in range(7)]
    nights = [n for n in nights if n]
    if nights:
        lines.append(f"Sen: śr. {sum(nights) / len(nights):.1f} h ({len(nights)} nocy z pomiarem)")
    if ratio is not None:
        if ratio >= 0.8:
            lines.append("Świetna robota - w przyszłym tygodniu lekka progresja.")
        elif ratio >= 0.5:
            lines.append("Większość zrobiona - progresję utrzymuję delikatną.")
        else:
            lines.append("Mniej niż połowa planu - w przyszłym tygodniu nie dokładam objętości.")
    return "\n".join(lines)
