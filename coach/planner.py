"""Planner tygodnia: respektuje zadeklarowane jednostki, resztę dobiera tak, by nie zmęczyć przed kluczowymi."""
from __future__ import annotations

import datetime as dt
import itertools
from dataclasses import dataclass, field

from .config import Profile
from .load import Fitness, planned_load
from .wellness import Ready

INF = float("inf")
LEVEL = {"easy": 0, "moderate": 1, "hard": 2}
LOAD_FLOOR = 150.0  # minimalny cel tygodniowy (gdy historia jest uboga)
LIGHT_SPORTS = {"surf", "swim", "other"}  # lekkie dla nóg: mogą dzielić dzień z biegiem/siłownią


@dataclass(frozen=True)
class Fixed:
    day: dt.date
    sport: str
    duration_min: int
    intensity: str = "moderate"

    @property
    def level(self) -> str:
        return "hard" if self.sport == "football" else self.intensity

    @property
    def light(self) -> bool:
        return self.sport in LIGHT_SPORTS and self.level != "hard"


@dataclass
class Session:
    day: dt.date
    kind: str  # fixed | run_easy | run_quality | gym | rest
    sport: str
    duration_min: int
    intensity: str
    fixed: bool = False
    note: str = ""
    variant: str = ""  # np. A/B dla siłowni


@dataclass
class WeekPlan:
    week_start: dt.date
    mode: str  # start | build | deload | sick
    sessions: list[Session]
    notes: list[str] = field(default_factory=list)
    est_load: float = 0.0
    target_load: float = 0.0


def _round5(x: float) -> int:
    return int(round(x / 5) * 5)


def _choose_mode(f: Fitness) -> str:
    if f.n_activities < 8:
        return "start"
    if f.tsb < -20 or (f.ctl > 20 and f.atl > 1.4 * f.ctl):
        return "deload"
    return "build"


def _top(fl: list[Fixed]) -> str:
    return max((f.level for f in fl), key=LEVEL.get)


def _task_penalty(kind: str, idx: int, fixed: dict, heavy: dict, prior: dict, nogym: set) -> float:
    """Kara za postawienie zadania `kind` w dniu `idx` (0..6)."""
    level = {"run_easy": "easy", "run_quality": "hard", "gym": "moderate"}[kind]
    if idx in heavy or (kind == "gym" and idx in nogym):
        return INF
    pen = 6.0 if idx in fixed else 0.0  # dzielenie dnia z lekką jednostką (np. surfing)
    if idx + 1 in heavy:  # dzień przed zadeklarowaną ciężką jednostką
        pen += {"hard": 100, "moderate": 8, "easy": 2}[level]
    prev = _top(heavy[idx - 1]) if idx - 1 in heavy else prior.get(idx - 1)
    if prev in ("hard", "moderate"):  # dzień po cięższej jednostce
        pen += {"hard": 100, "moderate": 10, "easy": 3}[level] * (1.0 if prev == "hard" else 0.4)
    prev2 = _top(heavy[idx - 2]) if idx - 2 in heavy else prior.get(idx - 2)
    if kind == "run_quality" and (prev2 == "hard" or (idx + 2) in heavy):
        pen += 15
    return pen


def _score(assign: dict[int, str], fixed: dict, heavy: dict, prior: dict, nogym: set) -> float:
    total = 0.0
    for idx, kind in assign.items():
        total += _task_penalty(kind, idx, fixed, heavy, prior, nogym)
        if total == INF:
            return INF
    occ: dict[int, list[str]] = {i: [k] for i, k in assign.items()}
    for i, fl in fixed.items():
        for f in fl:
            occ.setdefault(i, []).append("run_fixed" if f.sport == "run" else "fixed")
    if len(occ) >= 7:
        total += 50  # brak dnia wolnego
    for i in range(7):
        a, b = occ.get(i, []), occ.get(i + 1, [])
        if any(k.startswith("run") for k in a) and any(k.startswith("run") for k in b):
            total += 6  # biegi dzień po dniu
        if ("run_quality" in a and "gym" in b) or ("gym" in a and "run_quality" in b):
            total += 10
        if "gym" in a and "gym" in b:
            total += 12  # full body wymaga ~48 h przerwy
        if i + 2 < 7 and i in occ and i + 1 in occ and i + 2 in occ:
            total += 4  # trzy dni z rzędu
    return total


def _best(tasks: list[str], free: list[int], fixed: dict, heavy: dict, prior: dict, nogym: set):
    best: tuple[float, dict[int, str]] | None = None
    for k in range(len(tasks), 0, -1):
        for days in itertools.permutations(free, k):
            assign = dict(zip(days, tasks[:k]))
            s = _score(assign, fixed, heavy, prior, nogym)
            if s < INF and (best is None or s < best[0] or (s == best[0] and sorted(assign) < sorted(best[1]))):
                best = (s, assign)
        if best is not None:
            return k, best[0], best[1]
    return 0, 0.0, {}


def _sick_week(week_start, days, fixed_list, today, p) -> WeekPlan:
    sessions: list[Session] = []
    for d in days:
        if today and d < today:
            continue
        fx = [f for f in fixed_list if f.day == d]
        for f in fx:
            sessions.append(Session(d, "fixed", f.sport, f.duration_min, f.level, True,
                                    "TYLKO jeśli będziesz zdrowy; inaczej odpuść"))
        if not fx:
            sessions.append(Session(d, "rest", "rest", 0, "easy", note="choroba"))
    notes = [
        "Tryb choroby: zero treningów, dopóki nie poczujesz się lepiej. Odpoczynek, sen, nawodnienie.",
        "Zasada ostrożności: objawy tylko „powyżej szyi” (katar, gardło) - ewentualnie spokojny spacer; "
        "gorączka, kaszel „w płucach”, bóle mięśni lub ból w klatce - bez wysiłku, a przy niepokojących objawach do lekarza.",
        "Gdy poczujesz się lepiej, napisz „wyzdrowiałem” - ułożę łagodny powrót (bez jakości i z niższą objętością).",
    ]
    return WeekPlan(week_start, "sick", sessions, notes, 0.0, 0.0)


def plan_week(week_start: dt.date, fixed_list: list[Fixed], blocked: set[dt.date], fit: Fitness,
              p: Profile, *, today: dt.date | None = None, health: str = "ok",
              no_gym_days: frozenset | set = frozenset(), readiness: Ready | None = None,
              progress: bool = True) -> WeekPlan:
    days = [week_start + dt.timedelta(days=i) for i in range(7)]
    if today:  # przeszłe dni nie są planowane
        fixed_list = [f for f in fixed_list if f.day >= today]
        blocked = set(blocked) | {d for d in days if d < today}
    fixed_list = [f for f in fixed_list if f.day in days]
    if health == "sick":
        return _sick_week(week_start, days, fixed_list, today, p)

    mode = "deload" if health == "recovering" else _choose_mode(fit)
    notes: list[str] = []
    fixed: dict[int, list[Fixed]] = {}
    for f in fixed_list:
        fixed.setdefault((f.day - week_start).days, []).append(f)
    heavy = {i: [f for f in fl if not f.light] for i, fl in fixed.items()}
    heavy = {i: fl for i, fl in heavy.items() if fl}
    nogym = {i for i, d in enumerate(days) if d in no_gym_days}
    prior = fit.prior
    free = [i for i in range(7) if i not in heavy and days[i] not in blocked]

    fixed_runs = sum(f.sport == "run" for f in fixed_list)
    runs = max(0, p.min_runs - fixed_runs)  # zadeklarowane biegi liczą się do minimum
    gym_n = 0 if len(nogym) >= 7 else p.gym_sessions
    allow_quality = mode == "build" and runs >= 2
    run_tasks = (["run_easy"] * (runs - 1) + ["run_quality" if allow_quality else "run_easy"]) if runs else []
    tasks = run_tasks + ["gym"] * gym_n
    k, score, assign = _best(tasks, free, fixed, heavy, prior, nogym)
    if allow_quality and tasks:  # jakość tylko gdy nic nie kosztuje
        easy_tasks = ["run_easy"] * runs + ["gym"] * gym_n
        k2, score2, assign2 = _best(easy_tasks, free, fixed, heavy, prior, nogym)
        if k2 > k or (k2 == k and score > score2 + 3):
            k, assign, tasks = k2, assign2, easy_tasks
            notes.append("Bieg jakościowy zamieniony na spokojny - nie mieścił się bezpiecznie obok Twoich jednostek.")
    if nogym and gym_n:
        notes.append("Siłownia tylko w dni, w których jest dostępna (wyjazd).")
    dropped = len(tasks) - k
    if dropped > 0:
        notes.append(f"Nie zmieściłem {dropped} z {len(tasks)} dodatkowych jednostek przy Twoich deklaracjach/blokadach.")
    n_runs = sum(1 for v in assign.values() if v.startswith("run")) + fixed_runs
    if n_runs < p.min_runs:
        notes.append(f"Uwaga: tylko {n_runs} bieg(i) w tygodniu (cel min. {p.min_runs}).")

    # --- objętość ---
    step = 1.1 if progress else 1.0  # po słabo zrealizowanym tygodniu nie dokładamy
    run_base = _round5(min(max((fit.run_min_avg * step) if fit.run_min_avg else 30, 25), 60))
    gym_min = 35 + 5 * min(fit.gym_weeks, 5)
    if mode == "start":
        run_base, gym_min = 30, 35  # bez historii: ostrożny start
    if mode == "deload":
        run_base, gym_min = _round5(run_base * 0.75), _round5(gym_min * 0.8)

    flex: list[Session] = []
    gyms = 0
    for idx in sorted(assign):
        kind, day = assign[idx], days[idx]
        if kind == "run_easy":
            flex.append(Session(day, kind, "run", run_base, "easy"))
        elif kind == "run_quality":
            flex.append(Session(day, kind, "run", run_base, "hard"))
        else:
            gyms += 1
            flex.append(Session(day, kind, "gym", gym_min, "moderate", variant="A" if gyms % 2 else "B"))

    fixed_load = sum(planned_load(f.sport, f.duration_min, f.level) for f in fixed_list)
    flex_load = sum(planned_load(s.sport, s.duration_min, s.intensity) for s in flex)
    avg = fit.weekly_avg4
    if mode == "start":
        target = max(avg * 1.1, 220.0, fixed_load * 1.1)
    elif mode == "deload":
        target = max(avg, LOAD_FLOOR) * 0.7
    else:
        target = max(avg, LOAD_FLOOR) * step
    lo = 0.5 if mode == "deload" else 0.6
    scale = min(1.0, max(lo, (target - fixed_load) / flex_load)) if flex_load > 0 else 1.0
    if scale < 1.0 and mode != "start":
        for s in flex:
            s.duration_min = max(20 if s.sport == "run" else 30, _round5(s.duration_min * scale))
        notes.append(f"Dodatkowe jednostki skrócone do ~{round(scale * 100)}% - cel obciążenia tygodnia to ok. {round(target)}.")
    if mode != "start" and fixed_load > target * 1.1:
        notes.append(f"Same Twoje deklaracje przekraczają ostatnią średnią o {round((fixed_load / max(target, 1) - 1) * 100)}% "
                     "- to cięższy tydzień, pilnuj snu i jedz lekko w dni wolne.")

    sessions = [Session(f.day, "fixed", f.sport, f.duration_min, f.level, True) for f in fixed_list] + flex
    taken = {s.day for s in sessions}
    for d in days:
        if d not in taken and not (today and d < today):
            sessions.append(Session(d, "rest", "rest", 0, "easy", note="niedostępny" if d in blocked else "odpoczynek"))
    sessions = [s for s in sessions if not (today and s.day < today)]
    sessions.sort(key=lambda s: (s.day, s.kind == "rest"))
    if all(s.kind != "rest" for s in sessions) and len(sessions) >= 7:
        notes.append("Brak dnia wolnego w tym tygodniu - jeśli poczujesz zmęczenie, skróć sesje lub odpuść bieg.")
    _annotate(sessions)
    ready_note = _apply_readiness(sessions, today, readiness)

    mode_note = {
        "start": "Tryb startowy: za mało historii, plan zachowawczy. Po 2-3 tygodniach z Garmina dopasuję progresję.",
        "build": ("Tryb budowania: delikatna progresja (+10% obciążenia względem ostatnich 4 tygodni)." if progress
                  else "Poprzedni tydzień zrealizowany w mniej niż połowie - utrzymuję objętość, bez dokładania."),
        "deload": ("Powrót po chorobie: lżejszy tydzień, bez jakości." if health == "recovering"
                   else f"Tryb regeneracji: zmęczenie wysokie (TSB {fit.tsb:.0f}) - lżejszy tydzień, bez jakości."),
    }[mode]
    notes.insert(0, mode_note)
    if ready_note:
        notes.insert(0, ready_note)
    if health == "recovering":
        notes.insert(1, "Tydzień warunkowy: zakłada, że wyzdrowiejesz. Jeśli nadal będziesz chory, napisz - odpuścimy treningi.")
        if fixed_runs >= 4:
            notes.insert(2, f"Zadeklarowałeś {fixed_runs} biegów po chorobie - rozważ max 3 lekkie, resztę zastąp spacerem/surfingiem.")
    est = sum(planned_load(s.sport, s.duration_min, s.intensity) for s in sessions if s.kind != "rest")
    return WeekPlan(week_start, mode, sessions, notes, est, target)


def _apply_readiness(sessions: list[Session], today: dt.date | None, ready: Ready | None) -> str | None:
    """Słaba regeneracja łagodzi dzisiejsze dodatkowe jednostki. Deklaracji nie ruszamy."""
    if not ready or ready.level not in ("caution", "low"):
        return None
    todays = [s for s in sessions if s.day == today and s.kind != "rest"]
    if not todays:
        return None
    for s in todays:
        if s.fixed:
            continue
        if s.kind == "run_quality":
            s.kind, s.intensity = "run_easy", "easy"
        if ready.level == "low":
            s.duration_min = max(20, _round5(s.duration_min * 0.75))
            if s.kind == "gym":
                s.intensity = "easy"
    head = "Słaba regeneracja dziś" if ready.level == "low" else "Uwaga na regenerację dziś"
    tail = "Twoje deklaracje zostają - słuchaj ciała." if any(s.fixed for s in todays) else "Dzisiejszy trening złagodzony."
    return f"⚠️ {head} ({', '.join(ready.reasons)}). {tail}"


def _annotate(sessions: list[Session]) -> None:
    one = dt.timedelta(days=1)
    heavy_days = {s.day for s in sessions if s.fixed and (s.sport not in LIGHT_SPORTS or s.intensity == "hard")}
    match_days = {s.day for s in sessions if s.fixed and s.sport == "football"}
    for s in sessions:
        bits = []
        if s.kind == "rest" and s.day - one in match_days:
            bits.append("regeneracja po meczu")
        if s.kind == "rest" and s.day + one in heavy_days:
            bits.append("świeże nogi przed kluczową jednostką")
        if s.kind in ("run_easy", "gym") and s.day + one in heavy_days:
            bits.append("lekko - dzień przed kluczową jednostką")
        if bits:
            keep = s.note if s.note and s.note != "odpoczynek" else ""
            s.note = (keep + "; " if keep else "") + ", ".join(bits)
