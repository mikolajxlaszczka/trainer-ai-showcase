"""Bot Telegram: odbiera deklaracje tygodnia i odpowiada planem.

Uruchomienie lokalne (nasłuch ciągły):  venv/bin/python -m coach.bot
Jednorazowe sprawdzenie (pod harmonogram, np. GitHub Actions):  venv/bin/python -m coach.bot --once
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import logging
import os
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from . import garmin_sync, manual, nlu, review, tg, wellness as well
from . import state as st
from .config import Profile
from .load import compute_fitness
from .plan import load_history
from .planner import plan_week
from .render import render_week

log = logging.getLogger("coach.bot")
TZ = ZoneInfo("Europe/Warsaw")
OFFSET_FILE = st.STATE_DIR / "telegram_offset.json"
HELP = """🤖 Jestem Twoim trenerem. Piszesz mi, co planujesz, a ja układam resztę tygodnia.

Przykłady:
• czw rower 3h, nd mecz
• w przyszłym tygodniu wyjeżdżam nad morze: codziennie surfing, bez siłowni
• jestem chory / wyzdrowiałem
• w czwartek jednak nie jadę na rower

Komendy:
/plan - plan na ten tydzień (od dziś)
/nastepny - plan na przyszły tydzień
/stan - Twoja forma i dane z Garmina
/sync - odśwież dane z Garmina
/wyczysc - skasuj wszystkie deklaracje"""


def default_activities(max_age_min: int = 60, force: bool = False):
    """(aktywności, tętno spoczynkowe, ostrzeżenie|None). Awarie Garmina są jawne, nie ciche."""
    path, warn = garmin_sync.OUT, None
    age = (time.time() - path.stat().st_mtime) / 60 if path.exists() else None
    if (force or age is None or age > max_age_min) and garmin_sync.TOKENS.exists():
        try:
            garmin_sync.sync()
            age = 0
        except Exception as exc:  # noqa: BLE001
            log.warning("sync Garmin nieudany: %s: %s", type(exc).__name__, exc)
            warn = f"⚠️ Nie udało się odświeżyć Garmina ({type(exc).__name__}). "
            warn += f"Używam danych sprzed {round(age / 60)} h." if age is not None else "Brak zapisanych danych."
    if not path.exists():
        return [], None, warn or "⚠️ Brak danych z Garmina - plan bez historii."
    rhr = json.loads(path.read_text(encoding="utf-8")).get("resting_hr")
    return load_history(str(path)), rhr, warn


def default_wellness() -> dict:
    path = garmin_sync.WELLNESS
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


class Bot:
    def __init__(self, *, interpret=nlu.interpret, activities=default_activities,
                 now=lambda: dt.datetime.now(TZ), state_path: Path | None = None, wellness=default_wellness):
        self.interpret, self.activities, self.now, self.state_path = interpret, activities, now, state_path
        self.wellness = wellness

    # --- planowanie ---
    def _health_for(self, state: dict, week_start: dt.date, today: dt.date) -> str:
        h, since = state["health"], state.get("health_since")
        if h == "recovering" and since and (today - dt.date.fromisoformat(since)).days > 7:
            h = "ok"  # powrót po chorobie trwa maks. tydzień
        in_week = week_start <= today < week_start + dt.timedelta(days=7)
        if in_week:
            return h
        return "recovering" if h == "sick" else "ok"

    def plan_obj(self, week_start: dt.date, state: dict, acts, rhr, today: dt.date):
        p = Profile(hr_rest=int(rhr)) if rhr else Profile()
        asof = max(week_start, today)
        fit = compute_fitness(acts, asof, p)
        shift = (asof - week_start).days
        fit = dataclasses.replace(fit, prior={k + shift: v for k, v in fit.prior.items()})
        days = {week_start + dt.timedelta(days=i) for i in range(7)}
        ready = well.readiness(self.wellness(), today) if today in days else None
        plan = plan_week(week_start, st.week_fixed(state, week_start), st.dates(state, "blocked") & days, fit, p,
                         today=today, health=self._health_for(state, week_start, today),
                         no_gym_days=st.dates(state, "no_gym") & days, readiness=ready,
                         progress=self._progress(week_start, today, acts))
        self._remember_plan(plan, today)
        return plan, p, fit

    def _plans_path(self) -> Path:
        return (self.state_path.parent if self.state_path else st.STATE_DIR) / "plans.json"

    def saved_plans(self) -> dict:
        path = self._plans_path()
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def _progress(self, week_start: dt.date, today: dt.date, acts) -> bool:
        """False, gdy poprzedni (już kończący się) tydzień zrealizowany w mniej niż połowie."""
        prev = week_start - dt.timedelta(days=7)
        if week_start - dt.timedelta(days=1) > today:
            return True
        ratio = review.completion(self.saved_plans().get(prev.isoformat(), []), review.week_acts(acts, prev))
        return ratio is None or ratio >= 0.5

    def _remember_plan(self, plan, today: dt.date) -> None:
        """Zapamiętuje ostatni plan tygodnia - raporty po aktywnościach porównują wykonanie z planem."""
        path, data = self._plans_path(), self.saved_plans()
        key = plan.week_start.isoformat()
        past = [e for e in data.get(key, []) if e["day"] < today.isoformat()]  # przegląd potrzebuje całego tygodnia
        data[key] = past + [
            {"day": s.day.isoformat(), "kind": s.kind, "sport": s.sport, "duration_min": s.duration_min,
             "intensity": s.intensity} for s in plan.sessions if s.kind != "rest"]
        for k in sorted(data)[:-6]:  # trzymamy ostatnie 6 tygodni
            del data[k]
        path.parent.mkdir(mode=0o700, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    def plan_text(self, week_start: dt.date, state: dict, acts, rhr, today: dt.date) -> str:
        plan, p, _ = self.plan_obj(week_start, state, acts, rhr, today)
        return render_week(plan, p)

    def plans(self, state, today, weeks: list[int]) -> str:
        acts, rhr, warn = self.activities()
        monday = today - dt.timedelta(days=today.weekday())
        out = [self.plan_text(monday + dt.timedelta(days=7 * w), state, acts, rhr, today) for w in weeks]
        return ("\n\n".join(out)) + (f"\n\n{warn}" if warn else "")

    def _next_week_relevant(self, state, today) -> bool:
        nxt = today - dt.timedelta(days=today.weekday()) + dt.timedelta(days=7)
        end = nxt + dt.timedelta(days=7)
        in_next = lambda d: nxt <= dt.date.fromisoformat(d) < end  # noqa: E731
        return any(in_next(s["day"]) for s in state["sessions"]) or any(in_next(d) for d in state["blocked"]) \
            or any(in_next(d) for d in state["no_gym"]) or state["health"] == "sick"

    # --- obsługa wiadomości ---
    def handle(self, text: str) -> str:
        today = self.now().date()
        state = st.load(self.state_path)
        cmd = text.strip().split()[0].lower().split("@")[0] if text.strip().startswith("/") else None
        if cmd in ("/start", "/help"):
            return HELP
        if cmd == "/plan":
            return self.plans(state, today, [0, 1] if today.weekday() >= 5 else [0])
        if cmd in ("/nastepny", "/next"):
            return self.plans(state, today, [1])
        if cmd == "/sync":
            acts, rhr, warn = self.activities(force=True)
            return warn or f"✅ Dane z Garmina odświeżone ({len(acts)} aktywności, RHR {rhr})."
        if cmd == "/stan":
            return self.status(state, today)
        if cmd == "/wyczysc":
            st.save(st.empty(), self.state_path)
            return "🗑️ Deklaracje skasowane."
        if cmd:
            return "Nie znam tej komendy.\n\n" + HELP

        new, reply, question = self.interpret(text, state, today)
        self._record_performed(new)
        if new["health"] != state["health"]:
            new["health_since"] = today.isoformat()
        elif new.get("health_since") is None:
            new["health_since"] = state.get("health_since")
        st.save(new, self.state_path)
        weeks = [0, 1] if self._next_week_relevant(new, today) else [0]
        parts = [reply] + ([f"❓ {question}"] if question else []) + [self.plans(new, today, weeks)]
        return "\n\n".join(p for p in parts if p)

    def _record_performed(self, new: dict) -> None:
        """„grałem" trafia do treningów ręcznych; „nie grałem" usuwa wpis i deklarację (bez ponownego dopisania)."""
        store = self.state_path.parent if self.state_path else st.STATE_DIR
        for s in new.pop("done", []):
            manual.add(store, s["day"], s["sport"], s["duration_min"])
        for s in new.pop("not_done", []):
            manual.remove(store, s["day"], s["sport"])
            new["sessions"] = [x for x in new["sessions"]
                               if (x["day"], x["sport"]) != (s["day"], s["sport"])]

    def status(self, state, today) -> str:
        acts, rhr, warn = self.activities()
        p = Profile(hr_rest=int(rhr)) if rhr else Profile()
        f = compute_fitness(acts, today, p)
        lines = ["📊 Stan",
                 f"Aktywności w danych: {len(acts)}, tętno spoczynkowe: {rhr}",
                 f"Forma (CTL): {f.ctl:.0f}   Zmęczenie (ATL): {f.atl:.0f}   Świeżość (TSB): {f.tsb:+.0f}",
                 f"Średnie obciążenie z 4 tygodni: {f.weekly_avg4:.0f}/tydz.",
                 f"Siłownia: {f.gym_weeks} tyg. z rzędu",
                 f"Zdrowie: {state['health']}",
                 self._wellness_line(today)]
        return "\n".join(lines + ([warn] if warn else []))


    def _wellness_line(self, today: dt.date) -> str:
        days = {k: v for k, v in self.wellness().items() if any(x is not None for x in v.values())}
        if not days:
            return "Sen/HRV: brak danych (noś zegarek w nocy i zsynchronizuj go z aplikacją)."
        last = days[max(days)]
        parts = [f"sen {last['sleep_h']:.1f} h" if last.get("sleep_h") else None,
                 f"HRV {last['hrv']:.0f}" if last.get("hrv") else None,
                 f"Body Battery maks. {last['body_battery']:.0f}" if last.get("body_battery") else None]
        return (f"Sen/HRV: {len(days)} dni z danymi, ostatnie {dt.date.fromisoformat(max(days)):%d.%m}: "
                + (", ".join(x for x in parts if x) or "tylko tętno spoczynkowe"))


# --- pętla Telegrama ---
def _load_offset() -> int | None:
    return json.loads(OFFSET_FILE.read_text())["offset"] if OFFSET_FILE.exists() else None


def _save_offset(n: int) -> None:
    OFFSET_FILE.parent.mkdir(mode=0o700, exist_ok=True)
    OFFSET_FILE.write_text(json.dumps({"offset": n}))


def process_updates(bot: Bot, updates: list[dict], token: str, chat_id: str, send=tg.send) -> int | None:
    last = None
    for u in updates:
        last = u["update_id"] + 1
        msg = u.get("message") or {}
        text = msg.get("text")
        if not text:
            continue
        if str(msg.get("chat", {}).get("id")) != str(chat_id):
            log.warning("ignoruję wiadomość z obcego czatu %s", msg.get("chat", {}).get("id"))
            continue
        log.info("wiadomość: %d znaków", len(text))  # bez treści: bywa o zdrowiu
        try:
            reply = bot.handle(text)
        except Exception as exc:  # noqa: BLE001
            log.exception("błąd obsługi wiadomości")
            reply = f"⚠️ Coś poszło nie tak ({type(exc).__name__}). Spróbuj ponownie lub napisz inaczej."
        send(token, chat_id, reply)
        _save_offset(last)
    return last


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="sprawdź nowe wiadomości raz i zakończ")
    ap.add_argument("--poll-timeout", type=int, default=30)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    load_dotenv(st.BASE / ".env")
    token, chat_id = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        log.error("Brak TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID w .env")
        return 2
    bot = Bot()
    log.info("start (%s)", "jednorazowo" if args.once else "nasłuch ciągły, Ctrl-C kończy")
    fails = 0
    while True:
        try:
            updates = tg.get_updates(token, _load_offset(), 0 if args.once else args.poll_timeout)
            fails = 0
            process_updates(bot, updates, token, chat_id)
        except KeyboardInterrupt:
            log.info("zatrzymano")
            return 0
        except Exception as exc:  # noqa: BLE001
            fails += 1
            log.error("błąd pętli (%d): %s: %s", fails, type(exc).__name__, exc)
            if args.once:
                tg.send(token, chat_id, f"🚨 Trainer_AI: błąd podczas sprawdzania wiadomości ({type(exc).__name__}).")
                return 1
            time.sleep(min(60, 5 * fails))
        if args.once:
            return 0


if __name__ == "__main__":
    sys.exit(main())
