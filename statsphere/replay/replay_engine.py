import argparse
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from statsphere.config import settings
from statsphere.connections import cassandra_conn, dgraph_conn, mongo_conn
from statsphere.loading import download_statsbomb
from statsphere.loading.dgraph_bulk import literal
from statsphere.replay import finalizer, match_events, odds_model
from statsphere.replay.control import SPEEDS

POLL_SECONDS = 0.5
MAX_WAIT_SECONDS = 5.0


class ReplayEngine:
    def __init__(self, match_id: str, speed: int, instant: bool = False, resume: bool = False):
        self.db = mongo_conn.get_db()
        self.session = cassandra_conn.get_session()
        self.writer = match_events.CassandraMatchWriter(self.session, settings.statsbomb_season_id)
        self.delete_scoreboard = self.session.prepare(
            "DELETE FROM scoreboard_by_date WHERE match_date = ? AND kickoff = ? AND match_id = ?")
        self.match = self.db.matches.find_one({"_id": match_id})
        if self.match is None:
            raise RuntimeError(f"Match {match_id} does not exist")
        self.speed = speed
        self.instant = instant
        self.resume = resume
        self.events = match_events.sort_events(download_statsbomb.read_events(match_id))
        self.home = self.match["home_team"]["team_id"]
        self.away = self.match["away_team"]["team_id"]
        self.state = {"home_goals": 0, "away_goals": 0, "home_reds": 0, "away_reds": 0}
        self.futures = []
        self.status = "live"
        self.last_poll = 0.0
        self.last_event = None

    def _flush(self, force: bool = False) -> None:
        if force or len(self.futures) >= 300:
            for f in self.futures:
                f.result()
            self.futures = []

    def _start(self) -> list:
        mid = self.match["_id"]
        if self.resume and self.match["status"] in ("live", "paused"):
            row = self.session.execute("SELECT last_event_index FROM match_state WHERE match_id = %s", (mid,)).one()
            done = row.last_event_index if row and row.last_event_index is not None else -1
            for ev in self.events:
                if ev["index"] <= done:
                    self._apply_state(ev)
            return [ev for ev in self.events if ev["index"] > done]
        if self.match["status"] != "scheduled":
            raise RuntimeError(f"Match {mid} is {self.match['status']}, only scheduled matches can be replayed")
        old_kickoff = self.match["kickoff"]
        now = datetime.now(timezone.utc).replace(microsecond=0)
        self.session.execute(self.delete_scoreboard, (old_kickoff.date(), old_kickoff, mid))
        self.match["kickoff"] = now
        self.db.matches.update_one({"_id": mid}, {"$set": {"status": "live", "kickoff": now,
                                                           "replay.started_at": now, "replay.speed": self.speed,
                                                           "replay.command": "run"}})
        found = dgraph_conn.query(f'{{ q(func: eq(match_id, "{mid}")) {{ uid }} }}').get("q", [])
        if found:
            dgraph_conn.get_client().txn().mutate(set_nquads=f'<{found[0]["uid"]}> <kickoff> {literal(now)} .',
                                                  commit_now=True)
        self.writer.write_state(self.match, 0, 0, 1, 0, 0, "live", self.speed, None, now)
        return list(self.events)

    def _apply_state(self, ev: dict) -> bool:
        changed = False
        g = match_events.goal_team(ev)
        if g == self.home:
            self.state["home_goals"] += 1
            changed = True
        elif g == self.away:
            self.state["away_goals"] += 1
            changed = True
        r = match_events.red_card_team(ev)
        if r == self.home:
            self.state["home_reds"] += 1
            changed = True
        elif r == self.away:
            self.state["away_reds"] += 1
            changed = True
        return changed

    def _poll(self) -> str:
        now = time.monotonic()
        if now - self.last_poll < POLL_SECONDS:
            return "run"
        self.last_poll = now
        replay = (self.db.matches.find_one({"_id": self.match["_id"]}, {"replay": 1}) or {}).get("replay") or {}
        speed = replay.get("speed")
        if speed in SPEEDS:
            self.speed = speed
        return replay.get("command", "run")

    def _set_status(self, status: str, ev: dict) -> None:
        self.status = status
        self.db.matches.update_one({"_id": self.match["_id"]}, {"$set": {"status": status}})
        self._write_state(self.last_event or ev)

    def _write_state(self, ev: dict) -> None:
        self.writer.write_state(self.match, self.state["home_goals"], self.state["away_goals"], ev["period"],
                                ev["minute"], ev["second"], self.status, self.speed, ev["index"],
                                datetime.now(timezone.utc))

    def _write_odds(self, minute: int) -> None:
        rates = self.match["goal_rates"]
        s = self.state
        probs = odds_model.probabilities(rates["home"], rates["away"], minute, s["home_goals"], s["away_goals"],
                                         s["home_reds"], s["away_reds"])
        history, latest = self.writer.odds_rows(self.match["_id"], minute, odds_model.odds_from_probabilities(probs),
                                                probs, True, datetime.now(timezone.utc))
        self.writer.write_odds(history, latest)

    def _write_event(self, ev: dict) -> None:
        t1, t2, t3 = self.writer.event_rows(self.match, ev, datetime.now(timezone.utc))
        self.futures.append(self.session.execute_async(self.writer.t1, t1))
        self.futures.append(self.session.execute_async(self.writer.t2, t2))
        if t3:
            self.futures.append(self.session.execute_async(self.writer.t3, t3))
        for tid, name in match_events.stat_increments(ev):
            self.futures.append(self.session.execute_async(self.writer.t5, (1, self.match["_id"], tid, name)))
        self._flush()

    def run(self) -> dict:
        pending = self._start()
        name = f"{self.match['home_team']['name']} vs {self.match['away_team']['name']}"
        print(f"Replaying {name} at x{self.speed}{' (instant)' if self.instant else ''}", flush=True)
        base_real = time.monotonic()
        base_clock = None
        minute = -1
        stopping = self.instant
        for ev in pending:
            clock = ev["minute"] * 60 + ev["second"]
            if base_clock is None:
                base_clock = clock
            while not stopping:
                speed_before = self.speed
                command = self._poll()
                if self.speed != speed_before:
                    base_real, base_clock = time.monotonic(), clock
                if command == "stop":
                    stopping = True
                    break
                if command == "pause":
                    if self.status != "paused":
                        self._flush(force=True)
                        self._set_status("paused", ev)
                        print("\nPaused", flush=True)
                    time.sleep(POLL_SECONDS)
                    continue
                if self.status == "paused":
                    self._set_status("live", ev)
                    print("Resumed", flush=True)
                    base_real, base_clock = time.monotonic(), clock
                wait = base_real + (clock - base_clock) / self.speed - time.monotonic()
                if wait <= 0:
                    break
                time.sleep(min(wait, POLL_SECONDS, MAX_WAIT_SECONDS))
            self._write_event(ev)
            self.last_event = ev
            changed = self._apply_state(ev)
            if ev["minute"] != minute or changed:
                if ev["minute"] != minute:
                    for m in range(minute + 1, ev["minute"] + 1):
                        self._write_odds(m + 1)
                    minute = ev["minute"]
                self._write_state(ev)
                if not stopping:
                    print(f"\r  min {ev['minute'] + 1:>3}  {self.match['home_team']['name']} "
                          f"{self.state['home_goals']}-{self.state['away_goals']} {self.match['away_team']['name']}   ",
                          end="", flush=True)
        self._flush(force=True)
        last = self.events[-1]
        self.status = "finished"
        self._write_state(last)
        print(f"\nFull time: {self.state['home_goals']}-{self.state['away_goals']}", flush=True)
        result = finalizer.finalize(self.match["_id"])
        print(f"Finalizer: {result}", flush=True)
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Replay a recorded match as if it were live.")
    parser.add_argument("match_id")
    parser.add_argument("--speed", type=int, default=60, choices=SPEEDS)
    parser.add_argument("--instant", action="store_true", help="write every event at once, used by tests")
    parser.add_argument("--resume", action="store_true", help="continue a replay that stopped halfway")
    args = parser.parse_args()
    ReplayEngine(args.match_id, args.speed, args.instant, args.resume).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
