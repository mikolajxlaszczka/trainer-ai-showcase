# Trainer_AI - osobisty trener w Telegramie

Agent, który pomaga utrzymać formę zimą: czyta treningi i sen z Garmin Connect, układa plan tygodnia wokół
tego, co sam zadeklarujesz (mecz, długi rower, wyjazd), i pisze o tym na Telegramie.

> *A personal training coach bot: Garmin data + Claude for free-text understanding + a rule-based, testable
> weekly planner, running serverless on GitHub Actions.*

> Publiczna kopia kodu. Działająca instancja żyje w prywatnym repozytorium (sekrety i dane zostają tam).

## Co potrafi

- **Deklaracje zwykłym językiem** („czw rower 3h, nd mecz”, „jestem chory”) - rozumie je Claude API
  ze strukturalną odpowiedzią JSON; gdy API nie działa, przejmuje prosty parser i bot o tym mówi.
- **Plan tygodnia** - reguły i przeszukiwanie rozmieszczeń: ciężkie dni nie sąsiadują, min. 2 biegi, siłownia
  z progresją, lżejszy tydzień przy zmęczeniu lub po chorobie.
- **Model obciążenia** - jedna skala dla biegu, roweru, siłowni i piłki (CTL / ATL / TSB).
- **Codzienna poranna wiadomość** - przychodzi po przebudzeniu (gdy zegarek odda dane o śnie): wynik snu
  i plan na dzień; ostrzeżenie przy słabej regeneracji.
- **Raporty** po aktywnościach (plan vs wykonanie) i niedzielny przegląd tygodnia.
- **Mecze spoza zegarka** - doliczane automatycznie albo zgłaszane słowami „grałem / nie grałem”.

## Jak to działa

```
cron-job.org (co 20 min) ──> GitHub Actions ──> coach.bot  <── Telegram
                                             └─> coach.jobs <── Garmin Connect
                                  stan: cache Actions (poza repozytorium)
```

Planowanie, raporty i alerty to zwykły, deterministyczny Python. Model językowy tłumaczy tylko wiadomość na
dane, które przed użyciem przechodzą walidację (`coach/state.py::sanitize`).

| Moduł | Odpowiada za |
|---|---|
| `coach/planner.py`, `coach/load.py` | plan tygodnia i model obciążenia |
| `coach/bot.py`, `coach/tg.py`, `coach/nlu.py` | Telegram i rozumienie tekstu |
| `coach/jobs.py`, `coach/review.py` | zadania cykliczne i przegląd tygodnia |
| `coach/garmin_sync.py`, `coach/wellness.py`, `coach/manual.py` | dane o treningach i regeneracji |

## Uruchomienie

```bash
python3 -m venv venv && venv/bin/pip install -r requirements.txt
venv/bin/python -m unittest discover -s tests   # testy, bez sieci i kluczy
venv/bin/python -m coach.plan --week-start 2026-12-14 --declare "czw rower 3h, nd mecz"   # plan bez usług
```

Pełny bot wymaga w `.env` zmiennych `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `ANTHROPIC_API_KEY`
oraz jednorazowego `venv/bin/python garmin_login.py`. Potem `venv/bin/python -m coach.bot`.

W chmurze te same wartości są sekretami repozytorium (plus `GARMIN_TOKENS` i `STATE_SEED` - base64,
kopia startowa stanu). Zewnętrzny harmonogram wywołuje `workflow_dispatch` tokenem ograniczonym do tego
repozytorium (Actions: read and write).

## Bezpieczeństwo i prywatność

Sekrety i dane zdrowotne nie trafiają do gita. Logi zawierają liczniki, bez treści wiadomości.
Bot odpowiada tylko na jeden skonfigurowany czat.
