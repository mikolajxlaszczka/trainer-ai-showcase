import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

from coach import bot as botmod
from coach import jobs
from coach import manual
from coach import state as st
from coach.config import Profile
from tests.test_bot import history

TZ = ZoneInfo("Europe/Warsaw")
P = Profile()


def act(i, start, sport="run", mins=30, hr=150):
    return {"id": i, "start": start, "sport": sport, "type_key": sport, "duration_min": mins,
            "avg_hr": hr, "garmin_load": 50.0}


class Compare(unittest.TestCase):
    def test_no_plan(self):
        self.assertIn("nie było", jobs.compare(None, act(1, "2026-12-14T10:00:00"), P)[0].lower())

    def test_easy_run_too_hard_and_short(self):
        planned = {"kind": "run_easy", "duration_min": 40, "sport": "run"}
        out = " ".join(jobs.compare(planned, act(1, "2026-12-14T10:00:00", mins=25, hr=170), P))
        self.assertIn("Krócej", out)
        self.assertIn("Za mocno", out)

    def test_easy_run_ok(self):
        planned = {"kind": "run_easy", "duration_min": 30, "sport": "run"}
        out = " ".join(jobs.compare(planned, act(1, "2026-12-14T10:00:00", mins=30, hr=140), P))
        self.assertIn("zgodny", out)
        self.assertIn("w normie", out)


class RunJobs(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.file = self.dir / "activities.json"
        self.sent = []
        self.now = dt.datetime(2026, 12, 15, 12, 0, tzinfo=TZ)  # wtorek
        self.bot = botmod.Bot(activities=lambda **kw: (history(), 67.0, None), now=lambda: self.now,
                              state_path=self.dir / "d.json", wellness=lambda: {})

    def write(self, rows):
        self.file.write_text(json.dumps({"activities": rows}))

    def run_(self, now, sync=lambda: None):
        self.now = now
        return jobs.run_jobs(self.bot, lambda t: self.sent.append(t) or True, now, sync=sync,
                             store=self.dir, activities_file=self.file)

    def test_first_run_silent_then_report_for_new_activity(self):
        self.write([act(1, "2026-12-10T10:00:00")])
        self.assertEqual(self.run_(self.now), [])  # historia nie zalewa czatu
        self.write([act(1, "2026-12-10T10:00:00"), act(2, "2026-12-15T09:00:00", hr=172)])
        out = self.run_(self.now)
        self.assertEqual(len(out), 1)
        self.assertIn("Bieg", out[0])
        self.assertIn("Obciążenie", out[0])
        self.assertEqual(self.run_(self.now), [])  # drugi raz tej samej nie wysyła

    def test_monday_plan_once_per_week(self):
        self.write([])
        mon = dt.datetime(2026, 12, 14, 9, 0, tzinfo=TZ)
        out = self.run_(mon)  # plan tygodnia i poranna wiadomość, razem po przebudzeniu
        self.assertEqual(len(out), 2)
        self.assertIn("Plan na ten tydzień", out[0])
        self.assertEqual(self.run_(mon.replace(hour=11)), [])

    def test_monday_before_seven_waits(self):
        self.write([])
        self.assertEqual(self.run_(dt.datetime(2026, 12, 14, 6, 30, tzinfo=TZ), sync=lambda: None), [])

    def test_sunday_prompt_only_when_not_declared(self):
        self.write([])
        sun = dt.datetime(2026, 12, 13, 21, 0, tzinfo=TZ)
        out = self.run_(sun)  # najpierw przegląd tygodnia, potem pytanie
        self.assertEqual(len(out), 2)
        self.assertIn("Przegląd", out[0])
        self.assertIn("co planujesz", out[1])
        self.assertEqual(self.run_(sun.replace(hour=22)), [])

    def test_sunday_prompt_skipped_if_declared(self):
        self.write([])
        s = st.empty()
        s["sessions"] = [{"day": "2026-12-17", "sport": "bike", "duration_min": 120, "intensity": "moderate"}]
        st.save(s, self.dir / "d.json")
        out = self.run_(dt.datetime(2026, 12, 13, 19, 0, tzinfo=TZ))
        self.assertEqual([m for m in out if "co planujesz" in m], [])

    def test_sync_failure_alerts_once_after_threshold_and_recovers(self):
        self.write([])
        def boom():
            raise ConnectionError("dns")
        hour = dt.timedelta(hours=1)
        for _ in range(jobs.SYNC_ALERT_AFTER - 1):
            self.assertEqual(self.run_(self.now + hour, sync=boom), [])
        alert = self.run_(self.now + hour, sync=boom)
        self.assertEqual(len(alert), 1)
        self.assertIn("Garmin", alert[0])
        self.assertEqual(self.run_(self.now + hour, sync=boom), [])  # bez spamu
        back = self.run_(self.now + hour, sync=lambda: None)
        self.assertIn("znowu", back[0])

    def test_sync_not_attempted_at_night(self):
        self.write([])
        calls = []
        self.run_(dt.datetime(2026, 12, 15, 3, 0, tzinfo=TZ), sync=lambda: calls.append(1))
        self.assertEqual(calls, [])

    def declare_match(self, day):
        s = st.empty()
        s["sessions"] = [{"day": day, "sport": "football", "duration_min": 90, "intensity": "hard"}]
        st.save(s, self.dir / "d.json")

    def test_played_match_is_logged_once(self):
        self.write([])
        self.declare_match("2026-12-14")
        out = self.run_(self.now)
        self.assertEqual(len([m for m in out if "Doliczyłem mecz" in m]), 1)
        self.assertEqual(manual.load(self.dir)[0]["duration_min"], 90)
        self.assertEqual(self.run_(self.now.replace(hour=13)), [])
        self.assertEqual(len(manual.load(self.dir)), 1)

    def test_match_today_counts_only_in_the_evening_and_not_when_recorded(self):
        self.declare_match("2026-12-15")
        state = st.load(self.dir / "d.json")
        self.assertEqual(manual.auto_log(self.dir, state, [], self.now), [])
        evening = self.now.replace(hour=21)
        garmin = [act(1, "2026-12-15T19:00:00", sport="football")]
        self.assertEqual(manual.auto_log(self.dir, state, garmin, evening), [])
        self.assertEqual(len(manual.auto_log(self.dir, state, [], evening)), 1)

    def test_done_and_not_done_messages(self):
        self.declare_match("2026-12-14")
        def says(key, row):
            def fake(text, state, today):
                return {**state, key: [row]}, "ok", ""
            self.bot.interpret = fake
            self.bot.handle("x")
        says("done", {"day": "2026-12-14", "sport": "football", "duration_min": 60})
        self.assertEqual(manual.load(self.dir)[0]["duration_min"], 60)
        says("not_done", {"day": "2026-12-14", "sport": "football"})
        self.assertEqual(manual.load(self.dir), [])
        self.assertEqual(st.load(self.dir / "d.json")["sessions"], [])

    def morning(self, night):
        self.bot.wellness = lambda: {"2026-12-15": night} if night else {}

    def test_morning_waits_for_sleep_then_reports_score_and_plan_once(self):
        self.write([])
        self.declare_match("2026-12-15")
        self.morning(None)
        self.assertEqual(self.run_(self.now.replace(hour=7)), [])
        self.morning({"sleep_h": 7.4, "sleep_score": 82, "hrv": 61})
        out = self.run_(self.now.replace(hour=8))
        self.assertEqual(len(out), 1)
        self.assertIn("7.4 h, wynik 82/100", out[0])
        self.assertIn("Piłka", out[0])
        self.assertEqual(self.run_(self.now.replace(hour=9)), [])

    def test_without_sleep_data_weekday_waits_until_8_45_and_sends_score_later(self):
        self.write([])
        s = st.empty()
        s["health"] = "sick"
        st.save(s, self.dir / "d.json")
        self.morning(None)
        self.assertEqual(self.run_(self.now.replace(hour=8, minute=25)), [])
        out = self.run_(self.now.replace(hour=8, minute=45))
        self.assertEqual(len(out), 1)
        self.assertIn("brak danych", out[0])
        self.assertIn("odpoczynek", out[0])
        self.morning({"sleep_h": 8.1, "sleep_score": 77})
        late = self.run_(self.now.replace(hour=10))
        self.assertEqual(late, ["😴 Sen: 8.1 h, wynik 77/100"])
        self.assertEqual(self.run_(self.now.replace(hour=11)), [])

    def test_without_sleep_data_weekend_waits_until_ten(self):
        self.write([])
        self.morning(None)
        saturday = dt.datetime(2026, 12, 19, 9, 45, tzinfo=TZ)
        self.assertEqual(self.run_(saturday), [])
        self.assertEqual(len(self.run_(saturday.replace(hour=10, minute=5))), 1)


if __name__ == "__main__":
    unittest.main()
