import datetime as dt
import unittest

from coach import wellness
from coach.load import Fitness
from coach.planner import Fixed, plan_week
from coach.config import Profile

TODAY = dt.date(2026, 12, 16)  # środa
P = Profile()


def day(offset):
    return (TODAY - dt.timedelta(days=offset)).isoformat()


def rec(sleep=7.5, hrv=60, rhr=60, bb=80):
    return {"sleep_h": sleep, "hrv": hrv, "rhr": rhr, "body_battery": bb}


def history(today_rec, n=14):
    days = {day(i): rec() for i in range(1, n + 1)}
    days[day(0)] = today_rec
    return days


class FakeApi:
    def __init__(self, fail=()):
        self.calls, self.fail = [], set(fail)

    def get_sleep_data(self, d):
        self.calls.append(("sleep", d))
        if "sleep" in self.fail:
            raise RuntimeError("boom")
        return {"dailySleepDTO": {"sleepTimeSeconds": 27000, "sleepScores": {"overall": {"value": 81}}}}

    def get_hrv_data(self, d):
        return {"hrvSummary": {"lastNightAvg": 55}}

    def get_stats(self, d):
        return {"restingHeartRate": 62, "bodyBatteryHighestValue": 77}


class Fetch(unittest.TestCase):
    def test_parses_one_day(self):
        self.assertEqual(wellness.fetch_day(FakeApi(), TODAY),
                         ({"sleep_h": 7.5, "sleep_score": 81, "hrv": 55, "rhr": 62, "body_battery": 77}, 0))

    def test_missing_data_is_none_and_errors_are_counted(self):
        api = FakeApi(fail={"sleep"})
        api.get_hrv_data = lambda d: None
        record, errors = wellness.fetch_day(api, TODAY)
        self.assertEqual((record["sleep_h"], record["hrv"], errors), (None, None, 1))

    def test_update_backfills_in_batches_and_refreshes_recent_days(self):
        api = FakeApi()
        days, _ = wellness.update({}, api, TODAY, history_days=28, max_fetch=10)
        self.assertEqual(len(days), 10)
        self.assertIn(day(0), days)  # najnowsze najpierw
        api.calls.clear()
        days, _ = wellness.update(days, api, TODAY, history_days=28, max_fetch=10)
        fetched = [d for _, d in api.calls]
        self.assertIn(day(0), fetched)  # dzisiejsze dane mogły dopłynąć z zegarka
        self.assertIn(day(10), fetched)  # dalsze braki
        self.assertNotIn(day(5), fetched)  # stare, już pobrane

    def test_update_does_not_store_day_that_failed(self):
        days, errors = wellness.update({}, FakeApi(fail={"sleep"}), TODAY, history_days=2, max_fetch=10)
        self.assertEqual(days, {})
        self.assertEqual(errors, 2)


class Readiness(unittest.TestCase):
    def test_normal_night_is_ok(self):
        self.assertEqual(wellness.readiness(history(rec()), TODAY).level, "ok")

    def test_one_signal_is_caution(self):
        r = wellness.readiness(history(rec(sleep=5.0)), TODAY)
        self.assertEqual(r.level, "caution")
        self.assertIn("sen 5.0 h", r.reasons[0])

    def test_two_signals_are_low(self):
        r = wellness.readiness(history(rec(sleep=5.0, hrv=40)), TODAY)
        self.assertEqual((r.level, len(r.reasons)), ("low", 2))

    def test_no_data_today_is_unknown(self):
        days = history(rec())
        del days[day(0)]
        self.assertEqual(wellness.readiness(days, TODAY).level, "unknown")

    def test_hrv_without_baseline_is_not_judged(self):
        self.assertEqual(wellness.readiness(history(rec(hrv=20), n=3), TODAY).level, "ok")


class PlannerUsesReadiness(unittest.TestCase):
    fit = Fitness(30, 30, 0, 300, 40, 2, 20, {})

    def plan(self, readiness, fixed=()):
        # tylko dziś i jutro wolne, żeby coś na pewno wypadło na dziś
        monday = TODAY - dt.timedelta(days=2)
        blocked = {monday + dt.timedelta(days=i) for i in (4, 5, 6)}
        return plan_week(monday, list(fixed), blocked, self.fit, P, today=TODAY, readiness=readiness)

    def today(self, plan):
        return [s for s in plan.sessions if s.day == TODAY]

    def test_low_shortens_and_softens_today_only(self):
        base = self.plan(None)
        low = self.plan(wellness.Ready("low", ["sen 5.0 h", "HRV 40"]))
        b, s = self.today(base)[0], self.today(low)[0]
        self.assertNotEqual(b.kind, "rest")
        self.assertLess(s.duration_min, b.duration_min)
        self.assertNotEqual(s.intensity, "hard")
        self.assertIn("sen 5.0 h", " ".join(low.notes))
        self.assertEqual([(x.day, x.duration_min) for x in base.sessions if x.day != TODAY],
                         [(x.day, x.duration_min) for x in low.sessions if x.day != TODAY])

    def test_declared_session_is_never_changed(self):
        low = self.plan(wellness.Ready("low", ["sen 5.0 h"]), [Fixed(TODAY, "bike", 180)])
        self.assertEqual(self.today(low)[0].duration_min, 180)
        self.assertIn("sen 5.0 h", " ".join(low.notes))


if __name__ == "__main__":
    unittest.main()
