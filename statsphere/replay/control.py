import argparse
import os
import subprocess
import sys
from datetime import datetime, timezone

from statsphere.config import PROJECT_ROOT
from statsphere.connections import mongo_conn

SPEEDS = (1, 10, 60)
LOG_DIR = PROJECT_ROOT / "data" / "replay_logs"


class ReplayError(Exception):
    pass


def _match(match_id: str) -> dict:
    match = mongo_conn.get_db().matches.find_one({"_id": match_id}, {"status": 1, "replay": 1, "home_team": 1,
                                                                  "away_team": 1})
    if match is None:
        raise ReplayError(f"Match {match_id} does not exist")
    return match


def _check_speed(speed: int) -> None:
    if speed not in SPEEDS:
        raise ReplayError(f"Speed must be one of {SPEEDS}")


def start(match_id: str, speed: int, background: bool = True) -> dict:
    _check_speed(speed)
    match = _match(match_id)
    if match["status"] != "scheduled":
        raise ReplayError(f"Match {match_id} is {match['status']}, only scheduled matches can start")
    mongo_conn.get_db().matches.update_one({"_id": match_id}, {"$set": {"replay.command": "run", "replay.speed": speed,
                                                                         "replay.requested_at": datetime.now(timezone.utc)}})
    if not background:
        return {"match_id": match_id, "status": "starting", "speed": speed}
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = open(LOG_DIR / f"{match_id}.log", "w", encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0
    process = subprocess.Popen([sys.executable, "-m", "statsphere.replay.replay_engine", match_id, "--speed", str(speed)],
                               cwd=str(PROJECT_ROOT), stdout=log, stderr=subprocess.STDOUT, creationflags=flags)
    mongo_conn.get_db().matches.update_one({"_id": match_id}, {"$set": {"replay.pid": process.pid}})
    return {"match_id": match_id, "status": "starting", "speed": speed, "pid": process.pid}


def _command(match_id: str, command: str, allowed: tuple) -> dict:
    match = _match(match_id)
    if match["status"] not in allowed:
        raise ReplayError(f"Match {match_id} is {match['status']}, cannot {command}")
    mongo_conn.get_db().matches.update_one({"_id": match_id}, {"$set": {"replay.command": command}})
    return {"match_id": match_id, "command": command}


def pause(match_id: str) -> dict:
    return _command(match_id, "pause", ("live",))


def resume(match_id: str) -> dict:
    return _command(match_id, "run", ("paused",))


def stop(match_id: str) -> dict:
    return _command(match_id, "stop", ("live", "paused"))


def set_speed(match_id: str, speed: int) -> dict:
    _check_speed(speed)
    _match(match_id)
    mongo_conn.get_db().matches.update_one({"_id": match_id}, {"$set": {"replay.speed": speed}})
    return {"match_id": match_id, "speed": speed}


def status(match_id: str) -> dict:
    match = _match(match_id)
    replay = match.get("replay") or {}
    return {"match_id": match_id, "status": match["status"], "command": replay.get("command"),
            "speed": replay.get("speed"), "match": f"{match['home_team']['name']} vs {match['away_team']['name']}"}


def main() -> int:
    parser = argparse.ArgumentParser(description="Control match replays.")
    parser.add_argument("action", choices=["start", "pause", "resume", "stop", "speed", "status", "list"])
    parser.add_argument("match_id", nargs="?")
    parser.add_argument("--speed", type=int, default=60)
    args = parser.parse_args()
    try:
        if args.action == "list":
            for m in mongo_conn.get_db().matches.find({}, {"status": 1, "kickoff": 1, "home_team": 1, "away_team": 1}).sort("kickoff", 1):
                print(f"{m['_id']}  {m['kickoff']:%Y-%m-%d %H:%M}  {m['status']:<9}  {m['home_team']['name']} vs {m['away_team']['name']}")
            return 0
        if not args.match_id:
            raise ReplayError("match_id is required")
        actions = {"start": lambda: start(args.match_id, args.speed), "pause": lambda: pause(args.match_id),
                   "resume": lambda: resume(args.match_id), "stop": lambda: stop(args.match_id),
                   "speed": lambda: set_speed(args.match_id, args.speed), "status": lambda: status(args.match_id)}
        print(actions[args.action]())
        return 0
    except ReplayError as error:
        print(f"Error: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
