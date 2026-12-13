import datetime as dt
import unittest
from zoneinfo import ZoneInfo

from coach.config import Profile
from coach.declare import parse_declaration
from coach.load import Activity, compute_fitness, planned_load
from coach.planner import plan_week

TZ = ZoneInfo("Europe/Warsaw")
P = Profile()
MON = dt.date(2026, 12, 14)


def history(weeks=6, hr=140, run_min=40):
    """Syntetyczna, regularna historia: 2 biegi + rower + siłownia tygodniowo."""
    acts = []
    for w in range(1, weeks + 1):
        base = MON - dt.timedelta(days=7 * w)
        for off, sport, mins in [(0, "run", run_min), (2, "gym", 45), (3, "bike", 90), (5, "run", run_min)]:
            d = dt.datetime.combine(base + dt.timedelta(days=off), dt.time(18), TZ)
            acts.append(Activity(d, sport, mins, hr))
    return acts


class Declare(unittest.TestCase):
    def test_example(self):
        d = parse_declaration("czw rower 3h, nd mecz", MON)
        got = {(f.day.weekday(), f.sport, f.duration_min) for f in d.fixed}
        self.assertEqual(got, {(3, "bike", 180), (6, "football", 90)})

    def test_polish_forms_and_blocks(self):
        d = parse_declaration("w czwartek jazda na rowerze 2,5h; mecz w niedzielę; nie mogę w środę; zrób coś", MON)
        self.assertIn((3, "bike", 150), {(f.day.weekday(), f.sport, f.duration_min) for f in d.fixed})
        self.assertIn(dt.date(2026, 12, 16), d.blocked)
        self.assertEqual(len(d.unparsed), 1)

    def test_multi_day_and_h_min(self):
        d = parse_declaration("pon i pt bieg 45 min, sob rower 1h30", MON)
        got = {(f.day.weekday(), f.sport, f.duration_min) for f in d.fixed}
        self.assertEqual(got, {(0, "run", 45), (4, "run", 45), (5, "bike", 90)})


class Load(unittest.TestCase):
    def test_monotonic(self):
        self.assertGreater(planned_load("run", 60, "hard"), planned_load("run", 60, "easy"))
        self.assertGreater(planned_load("run", 90, "easy"), planned_load("run", 45, "easy"))

    def test_no_history(self):
        f = compute_fitness([], MON, P)
        self.assertEqual(f.n_activities, 0)

    def test_history_after_week_ignored(self):
        future = [Activity(dt.datetime.combine(MON + dt.timedelta(days=2), dt.time(9), TZ), "run", 60, 150)]
        self.assertEqual(compute_fitness(future, MON, P).n_activities, 0)


class Planner(unittest.TestCase):
    def plan(self, text, acts=None):
        d = parse_declaration(text, MON)
        fit = compute_fitness(acts if acts is not None else history(), MON, P)
        return plan_week(MON, d.fixed, d.blocked, fit, P), d

    def test_invariants_user_example(self):
        plan, d = self.plan("czw rower 3h, nd mecz")
        by = {s.day.weekday(): s for s in plan.sessions}
        self.assertEqual(len(plan.sessions), 7)
        self.assertTrue(by[3].fixed and by[6].fixed)  # deklaracje nietknięte
        runs = [s for s in plan.sessions if s.sport == "run"]
        self.assertGreaterEqual(len(runs), 2)
        self.assertTrue(any(s.kind == "rest" for s in plan.sessions))
        for s in plan.sessions:  # nic ciężkiego dzień przed kluczową jednostką
            nxt = by.get(s.day.weekday() + 1)
            if nxt and nxt.fixed and not s.fixed:
                self.assertNotEqual(s.kind, "run_quality")

    def test_day_after_match_is_not_hard(self):
        # mecz w niedzielę poprzedniego tygodnia -> poniedziałek nie może mieć jakości
        acts = history()
        acts.append(Activity(dt.datetime.combine(MON - dt.timedelta(days=1), dt.time(19), TZ), "football", 90, 160))
        fit = compute_fitness(acts, MON, P)
        plan = plan_week(MON, [], set(), fit, P)
        mon = next(s for s in plan.sessions if s.day == MON)
        self.assertNotEqual(mon.kind, "run_quality")

    def test_blocked_day_has_no_session(self):
        plan, _ = self.plan("czw rower 3h, nd mecz, nie mogę we wtorek, nie mogę w środę")
        for s in plan.sessions:
            if s.day.weekday() in (1, 2):
                self.assertEqual(s.kind, "rest")

    def test_fatigue_triggers_deload(self):
        acts = history(weeks=6, hr=140)
        for i in range(1, 6):  # ostatnie 5 dni bardzo ciężko
            acts.append(Activity(dt.datetime.combine(MON - dt.timedelta(days=i), dt.time(18), TZ), "run", 120, 175))
        plan, _ = self.plan("czw rower 2h", acts)
        self.assertEqual(plan.mode, "deload")
        self.assertFalse(any(s.kind == "run_quality" for s in plan.sessions))

    def test_fresh_athlete_gets_build_with_quality_when_possible(self):
        plan, _ = self.plan("")  # brak deklaracji: dużo miejsca
        self.assertEqual(plan.mode, "build")
        self.assertTrue(any(s.kind == "run_quality" for s in plan.sessions))

    def test_overbooked_week_drops_extras_not_declarations(self):
        plan, d = self.plan("pon rower 2h, wt rower 2h, sr rower 2h, czw mecz, pt rower 2h, sob rower 2h")
        self.assertEqual(sum(1 for s in plan.sessions if s.fixed), 6)
        self.assertTrue(any("Nie zmieściłem" in n or "Uwaga" in n for n in plan.notes))


if __name__ == "__main__":
    unittest.main()
