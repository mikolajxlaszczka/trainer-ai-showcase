"""Model obciążenia: jedna skala (TRIMP-like) dla wszystkich sportów + CTL/ATL/TSB."""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass

from .config import Profile

# udział rezerwy tętna (HRR) dla zaplanowanych jednostek bez danych o tętnie
INTENSITY_HRR = {"easy": 0.55, "moderate": 0.68, "hard": 0.82}
FOOTBALL_MIN_HRR = 0.75  # nieco więcej niż Twój bieg (ok. 0.69 HRR), bo interwałowo


@dataclass(frozen=True)
class Activity:
    start: dt.datetime
    sport: str  # run | bike | gym | football | other
    duration_min: float
    avg_hr: float | None = None


def _trimp(minutes: float, hrr: float) -> float:
    hrr = min(max(hrr, 0.0), 1.0)
    return minutes * hrr * 0.64 * math.exp(1.92 * hrr)


# sporty, w których średnie tętno jest niskie mimo długiego czasu (czekanie na falę, wiosłowanie, pływanie rekreacyjne)
SPORT_HRR_CAP = {"surf": 0.50, "swim": 0.60, "other": 0.50}


def planned_load(sport: str, minutes: float, intensity: str) -> float:
    hrr = INTENSITY_HRR[intensity]
    if sport in SPORT_HRR_CAP:
        hrr = min(hrr, SPORT_HRR_CAP[sport])
    if sport == "football":
        hrr = max(hrr, FOOTBALL_MIN_HRR)
    return _trimp(minutes, hrr)


def activity_load(a: Activity, p: Profile) -> float:
    if a.avg_hr:
        hrr = (a.avg_hr - p.hr_rest) / (p.hr_max - p.hr_rest)
    else:
        hrr = INTENSITY_HRR["moderate"]
    if a.sport == "football":
        hrr = max(hrr, FOOTBALL_MIN_HRR)
    return _trimp(a.duration_min, hrr)


def classify(load: float, sport: str) -> str:
    if sport == "football" or load >= 100:
        return "hard"
    return "moderate" if load >= 50 else "easy"


@dataclass(frozen=True)
class Fitness:
    ctl: float
    atl: float
    tsb: float
    weekly_avg4: float
    run_min_avg: float
    gym_weeks: int
    n_activities: int
    prior: dict[int, str]  # offset dni względem początku tygodnia (-1, -2) -> intensywność


def compute_fitness(acts: list[Activity], week_start: dt.date, p: Profile) -> Fitness:
    """Stan zawodnika na początek tygodnia `week_start` (tylko aktywności sprzed tej daty)."""
    hist = [a for a in acts if a.start.date() < week_start]
    if not hist:
        return Fitness(0, 0, 0, 0, 0, 0, 0, {})

    daily: dict[dt.date, float] = {}
    for a in hist:
        d = a.start.date()
        daily[d] = daily.get(d, 0.0) + activity_load(a, p)

    first = min(daily)
    warm = [daily.get(first + dt.timedelta(days=i), 0.0) for i in range(14)]
    ctl = atl = sum(warm) / 14  # start bez sztucznego "zmęczenia" przy krótkiej historii
    k_ctl, k_atl = 1 - math.exp(-1 / 28), 1 - math.exp(-1 / 7)
    d = first
    while d < week_start:
        x = daily.get(d, 0.0)
        ctl += (x - ctl) * k_ctl
        atl += (x - atl) * k_atl
        d += dt.timedelta(days=1)

    weeks = []
    for k in range(1, 5):
        lo, hi = week_start - dt.timedelta(days=7 * k), week_start - dt.timedelta(days=7 * (k - 1))
        weeks.append([a for a in hist if lo <= a.start.date() < hi])
    weekly_avg4 = sum(activity_load(a, p) for w in weeks for a in w) / 4
    runs = [a.duration_min for w in weeks for a in w if a.sport == "run"]
    gym_weeks = 0
    for w in weeks:
        if any(a.sport == "gym" for a in w):
            gym_weeks += 1
        else:
            break

    prior: dict[int, str] = {}
    for a in hist:
        off = (a.start.date() - week_start).days
        if off in (-1, -2):
            lvl = classify(activity_load(a, p), a.sport)
            rank = {"easy": 0, "moderate": 1, "hard": 2}
            if off not in prior or rank[lvl] > rank[prior[off]]:
                prior[off] = lvl
    return Fitness(ctl, atl, ctl - atl, weekly_avg4, sum(runs) / len(runs) if runs else 0.0,
                   gym_weeks, len(hist), prior)
