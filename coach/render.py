from __future__ import annotations

from .config import Profile
from .planner import Session, WeekPlan

DAYS_PL = ["Poniedziałek", "Wtorek", "Środa", "Czwartek", "Piątek", "Sobota", "Niedziela"]
SPORT_PL = {"bike": "🚴 Rower", "football": "⚽ Piłka", "run": "🏃 Bieg", "gym": "🏋️ Siłownia",
            "surf": "🏄 Surfing", "swim": "🏊 Pływanie", "other": "➕ Inne"}
GYM_DESC = {
    "A": "full body A: przysiad goblet, wiosłowanie hantlem, wyciskanie, RDL, plank (2-3 serie x 8-12, zapas 2-3 powt.)",
    "B": "full body B: wykroki, podciąganie z gumą/ściąganie drążka, pompki, hip thrust, dead bug (2-3 serie x 8-12)",
}


def hr_at(p: Profile, frac_hrr: float) -> int:
    """Tętno przy danym ułamku rezerwy tętna (Karvonen), spójne z modelem obciążenia."""
    return round(p.hr_rest + frac_hrr * (p.hr_max - p.hr_rest))


def describe(s: Session, p: Profile) -> str:
    if s.kind == "run_easy":
        return (f"{SPORT_PL['run']} spokojny {s.duration_min} min, tętno do ~{hr_at(p, .70)} bpm "
                "(rozmowa bez zadyszki - jeśli dociągasz do limitu, zwolnij)")
    if s.kind == "run_quality":
        reps = 4 if s.duration_min >= 40 else 3
        return (f"{SPORT_PL['run']} jakość {s.duration_min} min: 10' truchtu, {reps}x4' w tętnie "
                f"{hr_at(p, .85)}-{hr_at(p, .90)} bpm z 2' truchtu, reszta wybieganie")
    if s.kind == "gym":
        return f"{SPORT_PL['gym']} {s.duration_min} min - {GYM_DESC[s.variant or 'A']}"
    if s.kind == "fixed":
        h, m = divmod(s.duration_min, 60)
        dur = f"{h}h{m:02d}" if h else f"{m} min"
        return f"{SPORT_PL.get(s.sport, s.sport)} {dur} (Twoja deklaracja)"
    return "😴 Wolne"


def render_week(plan: WeekPlan, p: Profile) -> str:
    lines = [f"📅 Plan na tydzień od {plan.week_start:%d.%m}", ""]
    for s in plan.sessions:
        extra = f" ({s.note})" if s.note else ""
        lines.append(f"{DAYS_PL[s.day.weekday()]}: {describe(s, p)}{extra}")
    if plan.mode != "sick":
        lines += ["", f"Szacowane obciążenie: {plan.est_load:.0f} (cel ~{plan.target_load:.0f})"]
    lines += [""] + [f"• {n}" for n in plan.notes]
    return "\n".join(lines)
