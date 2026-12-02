import json
import sys
from concurrent.futures import ThreadPoolExecutor

import requests

from statsphere.config import PROJECT_ROOT, settings

BASE_URL = "https://raw.githubusercontent.com/statsbomb/open-data/master/data"
RAW_DIR = PROJECT_ROOT / "data" / "raw" / "statsbomb"


def _matches_path():
    return RAW_DIR / "matches" / f"{settings.statsbomb_competition_id}_{settings.statsbomb_season_id}.json"


def _fetch(url: str, path, force: bool) -> bool:
    if path.exists() and path.stat().st_size > 0 and not force:
        return False
    response = requests.get(url, timeout=180)
    response.raise_for_status()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(response.content)
    return True


def download(force: bool = False) -> int:
    _fetch(f"{BASE_URL}/competitions.json", RAW_DIR / "competitions.json", force)
    _fetch(f"{BASE_URL}/matches/{settings.statsbomb_competition_id}/{settings.statsbomb_season_id}.json",
           _matches_path(), force)
    match_ids = [str(m["match_id"]) for m in read_matches()]
    jobs = []
    for mid in match_ids:
        jobs.append((f"{BASE_URL}/events/{mid}.json", RAW_DIR / "events" / f"{mid}.json"))
        jobs.append((f"{BASE_URL}/lineups/{mid}.json", RAW_DIR / "lineups" / f"{mid}.json"))
    done = 0
    with ThreadPoolExecutor(max_workers=6) as pool:
        for _ in pool.map(lambda job: _fetch(job[0], job[1], force), jobs):
            done += 1
            print(f"\r  StatsBomb files: {done}/{len(jobs)}", end="", flush=True)
    print()
    return len(match_ids)


def read_competition() -> dict:
    data = json.loads((RAW_DIR / "competitions.json").read_text(encoding="utf-8"))
    for c in data:
        if str(c["competition_id"]) == settings.statsbomb_competition_id and str(c["season_id"]) == settings.statsbomb_season_id:
            return c
    raise RuntimeError("Competition and season from .env were not found in StatsBomb competitions.json")


def read_matches() -> list:
    return json.loads(_matches_path().read_text(encoding="utf-8"))


def read_events(match_id: str) -> list:
    return json.loads((RAW_DIR / "events" / f"{match_id}.json").read_text(encoding="utf-8"))


def read_lineups(match_id: str) -> list:
    return json.loads((RAW_DIR / "lineups" / f"{match_id}.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    total = download(force="--force" in sys.argv)
    print(f"Downloaded {total} matches into {RAW_DIR}")
