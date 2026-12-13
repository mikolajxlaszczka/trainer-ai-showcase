"""Jednorazowe, interaktywne logowanie do Garmin Connect (z MFA). Zapisuje tokeny do state/.

Uruchom w oknie Terminala (nie przez '!' w Claude Code):
    cd ~/Desktop/Trainer_AI && venv/bin/python garmin_login.py

Kolejność: e-mail -> hasło (ukryte) -> kod MFA, który Garmin wyśle na e-mail
(skrypt zapyta o niego dopiero w trakcie logowania). Zapisywane są wyłącznie tokeny.
`--check` sprawdza zapisane tokeny bez pytania o hasło.
"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from garminconnect import Garmin

TOKENSTORE = Path(__file__).resolve().parent / "state" / "garmin_tokens.json"


def verify(api: Garmin) -> None:
    acts = api.get_activities(0, 5)
    print(f"OK: konto odpowiada, pobrano {len(acts)} ostatnich aktywności.")
    for a in acts:
        print("  ", str(a.get("startTimeLocal"))[:16], a.get("activityType", {}).get("typeKey"))


def ask_mfa() -> str:
    print("\n>>> Garmin wysłał kod weryfikacyjny (sprawdź e-mail / aplikację).")
    return input("Kod MFA: ").strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="tylko sprawdź zapisane tokeny")
    args = ap.parse_args()

    if not sys.stdin.isatty():
        print("BŁĄD: skrypt musi działać w prawdziwym oknie Terminala (potrzebuje klawiatury).")
        print("Otwórz Terminal.app i wklej: cd ~/Desktop/Trainer_AI && venv/bin/python garmin_login.py")
        return 2

    TOKENSTORE.parent.mkdir(mode=0o700, exist_ok=True)
    try:
        if args.check:
            api = Garmin()
            api.login(str(TOKENSTORE))
        else:
            email = input("Garmin e-mail: ").strip()
            password = getpass.getpass("Garmin hasło (nie jest wyświetlane): ")
            print("Loguję... (może to potrwać kilkanaście sekund)")
            api = Garmin(email=email, password=password, prompt_mfa=ask_mfa)
            api.login(str(TOKENSTORE))
            if TOKENSTORE.exists():
                TOKENSTORE.chmod(0o600)
            print(f"Zalogowano. Tokeny zapisane w: {TOKENSTORE}")
        verify(api)
    except KeyboardInterrupt:
        print("\nPrzerwano.")
        return 1
    except Exception as exc:  # czytelny komunikat zamiast surowego traceback
        print(f"\nBŁĄD ({type(exc).__name__}): {exc}")
        if "429" in str(exc) or "Too Many" in str(exc):
            print("Garmin zablokował chwilowo logowania. Odczekaj ~30 min i spróbuj ponownie.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
