import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from coach import bot as botmod
from coach import nlu
from coach import state as st
from coach.config import Profile
from coach.load import Activity, compute_fitness
from coach.planner import Fixed, plan_week

TZ = ZoneInfo("Europe/Warsaw")
P = Profile()
MON = dt.date(2026, 12, 14)


def history(weeks=6):
    acts = []
    for w in range(1, weeks + 1):
        base = MON - dt.timedelta(days=7 * w)
        for off, sport, mins in [(0, "run", 40), (2, "gym", 45), (3, "bike", 90), (5, "run", 40)]:
            acts.append(Activity(dt.datetime.combine(base + dt.timedelta(days=off), dt.time(18), TZ), sport, mins, 140))
    return acts


def fit(week=MON):
    return compute_fitness(history(), week, P)


class PlannerExtensions(unittest.TestCase):
    def test_sick_week_has_no_training(self):
        plan = plan_week(MON, [Fixed(MON + dt.timedelta(days=3), "bike", 120)], set(), fit(), P, health="sick")
        self.assertEqual(plan.mode, "sick")
        self.assertFalse(any(s.kind in ("run_easy", "run_quality", "gym") for s in plan.sessions))

    def test_recovering_is_deload_without_quality(self):
        plan = plan_week(MON, [], set(), fit(), P, health="recovering")
        self.assertEqual(plan.mode, "deload")
        self.assertFalse(any(s.kind == "run_quality" for s in plan.sessions))

    def test_daily_surf_still_gets_runs_and_no_gym_on_trip(self):
        surf = [Fixed(MON + dt.timedelta(days=i), "surf", 120) for i in range(7)]
        days = {MON + dt.timedelta(days=i) for i in range(7)}
        plan = plan_week(MON, surf, set(), fit(), P, no_gym_days=days)
        self.assertGreaterEqual(sum(s.sport == "run" for s in plan.sessions), 2)  # biegi dzielą dzień z surfem
        self.assertFalse(any(s.kind == "gym" for s in plan.sessions))

    def test_declared_runs_count_toward_minimum(self):
        runs = [Fixed(MON + dt.timedelta(days=i), "run", 40) for i in (0, 2, 4)]
        plan = plan_week(MON, runs, set(), fit(), P)
        self.assertFalse(any(s.kind in ("run_easy", "run_quality") for s in plan.sessions))
        self.assertFalse(any("Nie zmieściłem" in n for n in plan.notes))

    def test_midweek_plan_skips_past_days(self):
        today = MON + dt.timedelta(days=3)
        plan = plan_week(MON, [], set(), fit(), P, today=today)
        self.assertTrue(all(s.day >= today for s in plan.sessions))

    def test_gym_not_on_no_gym_day(self):
        nogym = {MON + dt.timedelta(days=i) for i in range(0, 4)}
        plan = plan_week(MON, [], set(), fit(), P, no_gym_days=nogym)
        self.assertTrue(all(s.day not in nogym for s in plan.sessions if s.kind == "gym"))


class State(unittest.TestCase):
    def test_sanitize_rejects_garbage(self):
        today = dt.date(2026, 12, 11)
        raw = {"sessions": [
            {"day": "2026-12-17", "sport": "bike", "duration_min": 180, "intensity": "moderate"},
            {"day": "2026-12-17", "sport": "rm -rf", "duration_min": 60, "intensity": "easy"},
            {"day": "zły", "sport": "run", "duration_min": 60, "intensity": "easy"},
            {"day": "2026-12-18", "sport": "run", "duration_min": 99999, "intensity": "easy"},
            {"day": "2030-01-01", "sport": "run", "duration_min": 30, "intensity": "easy"}],
            "blocked": ["2026-12-16", "nie-data"], "health": "wtf"}
        out = st.sanitize(raw, today)
        self.assertEqual(len(out["sessions"]), 1)
        self.assertEqual(out["blocked"], ["2026-12-16"])
        self.assertEqual(out["health"], "ok")


class BotFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.now = dt.datetime(2026, 12, 11, 20, 0, tzinfo=TZ)  # piątek

    def make(self, interpret):
        return botmod.Bot(interpret=interpret, activities=lambda **kw: (history(), 67.0, None),
                          now=lambda: self.now, state_path=self.tmp / "d.json")

    def test_free_text_saves_state_and_returns_plan(self):
        def fake(text, state, today):
            new = st.empty()
            new["sessions"] = [{"day": "2026-12-17", "sport": "bike", "duration_min": 180, "intensity": "moderate"}]
            return new, "Przyjęłam rower w czwartek.", ""
        out = self.make(fake).handle("czw rower 3h")
        self.assertIn("Plan na tydzień", out)
        self.assertEqual(len(st.load(self.tmp / "d.json")["sessions"]), 1)

    def test_commands(self):
        b = self.make(lambda *a: (st.empty(), "", ""))
        self.assertIn("/plan", b.handle("/help"))
        self.assertIn("Stan", b.handle("/stan"))
        self.assertIn("Plan na tydzień", b.handle("/plan"))

    def test_sick_message_sets_health_and_plan(self):
        def fake(text, state, today):
            new = st.empty(); new["health"] = "sick"
            return new, "Zdrowiej!", ""
        out = self.make(fake).handle("jestem chory")
        self.assertIn("Tryb choroby", out)

    def test_foreign_chat_is_ignored(self):
        sent = []
        with mock.patch.object(botmod, "OFFSET_FILE", self.tmp / "off.json"):
            b = self.make(lambda *a: (st.empty(), "x", ""))
            upd = [{"update_id": 5, "message": {"text": "/plan", "chat": {"id": 999}}},
                   {"update_id": 6, "message": {"text": "/help", "chat": {"id": 111}}}]
            botmod.process_updates(b, upd, "tok", "111", send=lambda t, c, m: sent.append((c, m)) or True)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], "111")

    def test_handler_error_is_reported_not_swallowed(self):
        sent = []
        def boom(*a):
            raise RuntimeError("x")
        with mock.patch.object(botmod, "OFFSET_FILE", self.tmp / "off.json"):
            botmod.process_updates(self.make(boom), [{"update_id": 1, "message": {"text": "hej", "chat": {"id": 1}}}],
                                   "t", "1", send=lambda t, c, m: sent.append(m) or True)
        self.assertIn("Coś poszło nie tak", sent[0])


class NluFallback(unittest.TestCase):
    def test_no_api_key_uses_rule_parser_and_says_so(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            new, reply, q = nlu.interpret("czw rower 3h, nd mecz", st.empty(), dt.date(2026, 12, 11))
        self.assertEqual({s["sport"] for s in new["sessions"]}, {"bike", "football"})
        self.assertIn("Tryb uproszczony", reply)


if __name__ == "__main__":
    unittest.main()
