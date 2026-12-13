"""Start środowiska CI: odtwarza stan i tokeny Garmina z sekretów, gdy cache jest pusty.

Cache Actions może zniknąć (np. po 7 dniach bez użycia), więc sekrety STATE_SEED i GARMIN_TOKENS
(base64) służą jako kopia startowa. Istniejące pliki z cache NIGDY nie są nadpisywane.
"""
from __future__ import annotations

import base64
import io
import logging
import os
import tarfile
from pathlib import Path

from . import state as st

log = logging.getLogger("coach.ci_seed")
ALLOWED = {"declarations.json", "manual_activities.json", "jobs.json", "plans.json", "telegram_offset.json"}


def seed(state_dir: Path, state_seed_b64: str | None, garmin_tokens_b64: str | None) -> list[str]:
    done: list[str] = []
    state_dir.mkdir(mode=0o700, exist_ok=True)
    tokens = state_dir / "garmin_tokens.json"
    if garmin_tokens_b64 and not tokens.exists():
        tokens.write_bytes(base64.b64decode(garmin_tokens_b64))
        tokens.chmod(0o600)
        done.append(tokens.name)
    if state_seed_b64:
        with tarfile.open(fileobj=io.BytesIO(base64.b64decode(state_seed_b64)), mode="r:gz") as tar:
            for m in tar.getmembers():
                target = state_dir / m.name
                # tylko znane, płaskie pliki zwykłe - żadnych ścieżek, linków ani nadpisywania
                if m.name not in ALLOWED or not m.isfile() or target.exists():
                    continue
                target.write_bytes(tar.extractfile(m).read())
                target.chmod(0o600)
                done.append(m.name)
    return done


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    done = seed(st.STATE_DIR, os.getenv("STATE_SEED"), os.getenv("GARMIN_TOKENS"))
    log.info("odtworzono z sekretów: %s", ", ".join(done) or "nic (cache aktualny)")


if __name__ == "__main__":
    main()
