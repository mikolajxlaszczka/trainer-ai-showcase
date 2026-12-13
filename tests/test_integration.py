import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from coach import bot as botmod
from coach import garmin_sync, jobs, review
from coach.config import Profile
from coach.load import Activity, Fitness
from coach.planner import plan_week
from tests.test_bot import history
from tests.test_wellness import FakeApi, rec

TZ = ZoneInfo("Europe/Warsaw")
P = Profile()
MON = dt.date(2026, 12, 14)


def tmp():
    return Path(tempfile.mkdtemp())


def tired_days(today):
    days = {(today - dt.timedelta(days=i)).isoformat(): rec() for i in range(1, 15)}
    days[today.isoformat()] = rec(sleep=4.5, hrv=30)
    return days


def make_bot(folder, now, wellness=lambda: {}):
    return botmod.Bot(activities=lambda **kw: (history(), 67.0, None), now=lambda: now,
                      state_path=folder / "d.json", wellness=wellness)


def entry(day, sport, kind="run_easy"):
    return {"day": day.isoformat(), "kind": kind, "sport": sport, "duration_min": 30, "intensity": "easy"}


def done(day, sport, mins=30):
    return Activity(dt.datetime.combine(day, dt.time(10)), sport, mins, 140)


class Sync(unittest.TestCase):
    def run_sync(self, api):
        folder = tmp()
        api.get_activities_by_date = lambda a, b: []
        api.get_rhr_day = lambda d: {}
        with mock.patch.object(garmin_sync, "OUT", folder / "a.json"), \
                mock.patch.object(garmin_sync, "WELLNESS", folder / "w.json"), \
                mock.patch.object(garmin_sync, "login", lambda: api):
            garmin_sync.sync(today=MON)
        return folder

    def test_sync_saves_wellness_and_logs_only_counts(self):
        with self.assertLogs("coach.garmin", "INFO") as logs:
            folder = self.run_sync(FakeApi())
        days = json.loads((folder / "w.json").read_text())
        self.assertEqual(days[MON.isoformat()]["hrv"], 55)
        text = " ".join(logs.output)
        self.assertIn("HRV 10", text)
        self.assertNotIn("7.5", text)  # żadnych wartości zdrowotnych w logach

    def test_broken_wellness_does_not_break_activity_sync(self):
        api = FakeApi()
        api.get_stats = None  # wywołanie rzuci wyjątek
        with self.assertLogs("coach.garmin", "WARNING"):
            folder = self.run_sync(api)
        self.assertTrue((folder / "a.json").exists())


class BotWellness(unittest.TestCase):
    now = dt.datetime(2026, 12, 16, 9, 0, tzinfo=TZ)

    def test_status_shows_sleep_data_coverage(self):
        bot = make_bot(tmp(), self.now, lambda: tired_days(self.now.date()))
        out = bot.handle("/stan")
        self.assertIn("15 dni", out)
        self.assertIn("sen 4.5 h", out)

    def test_status_says_when_there_is_no_data(self):
        self.assertIn("brak", make_bot(tmp(), self.now).handle("/stan").lower())

    def test_replanning_keeps_past_days(self):
        folder = tmp()
        (folder / "plans.json").write_text(json.dumps({MON.isoformat(): [entry(MON, "run")]}))
        make_bot(folder, self.now).handle("/plan")
        week = json.loads((folder / "plans.json").read_text())[MON.isoformat()]
        self.assertIn(MON.isoformat(), [e["day"] for e in week])

    def test_message_text_is_not_logged(self):
        update = {"update_id": 1, "message": {"text": "jestem chory", "chat": {"id": 5}}}
        with mock.patch.object(botmod, "_save_offset"), self.assertLogs("coach.bot", "INFO") as logs:
            botmod.process_updates(mock.Mock(handle=lambda t: "ok"), [update], "t", "5", send=lambda *a: True)
        self.assertNotIn("chory", " ".join(logs.output))


class Jobs(unittest.TestCase):
    def run_(self, folder, now, wellness):
        sent = []
        (folder / "a.json").write_text(json.dumps({"activities": []}))
        jobs.run_jobs(make_bot(folder, now, wellness), lambda t: sent.append(t) or True, now,
                      sync=lambda: None, store=folder, activities_file=folder / "a.json")
        return sent

    def test_morning_warning_once_when_recovery_is_low(self):
        folder, now = tmp(), dt.datetime(2026, 12, 15, 9, 0, tzinfo=TZ)
        (folder / "d.json").write_text(json.dumps({"sessions": [
            {"day": now.date().isoformat(), "sport": "bike", "duration_min": 120, "intensity": "moderate"}]}))
        data = lambda: tired_days(now.date())  # noqa: E731
        first = self.run_(folder, now, data)
        second = self.run_(folder, now, data)
        self.assertEqual(len([t for t in first if "Słaba regeneracja" in t]), 1)
        self.assertEqual([t for t in second if "Słaba regeneracja" in t], [])

    def test_sunday_review_is_sent_once(self):
        folder, now = tmp(), dt.datetime(2026, 12, 20, 21, 0, tzinfo=TZ)
        (folder / "plans.json").write_text(json.dumps({MON.isoformat(): [entry(MON, "run")]}))
        first = self.run_(folder, now, lambda: {})
        self.assertEqual(len([t for t in first if "Przegląd tygodnia" in t]), 1)
        self.assertEqual([t for t in self.run_(folder, now, lambda: {}) if "Przegląd" in t], [])


class Review(unittest.TestCase):
    planned = [entry(MON, "run"), entry(MON + dt.timedelta(days=2), "run"),
               entry(MON + dt.timedelta(days=4), "gym", "gym")]

    def test_counts_sessions_done_on_other_day_once(self):
        acts = [done(MON + dt.timedelta(days=1), "run")]
        self.assertEqual(review.matched(self.planned, acts), {"run": (1, 2), "gym": (0, 1)})

    def test_text_has_totals_sleep_and_verdict(self):
        acts = [done(MON, "run")]
        out = review.weekly_review(self.planned, acts, {MON.isoformat(): rec(sleep=7.0)}, MON, P)
        self.assertIn("1 z 3", out)
        self.assertIn("śr. 7.0 h", out)
        self.assertIn("nie dokładam", out)

    def test_nothing_planned_and_nothing_done_gives_no_review(self):
        self.assertIsNone(review.weekly_review([], [], {}, MON, P))

    def test_poor_week_stops_progression(self):
        fit = Fitness(30, 30, 0, 300, 40, 2, 20, {})
        up = plan_week(MON, [], set(), fit, P)
        hold = plan_week(MON, [], set(), fit, P, progress=False)
        self.assertLess(hold.target_load, up.target_load)


if __name__ == "__main__":
    unittest.main()
