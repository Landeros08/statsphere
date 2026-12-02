import uuid
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from cassandra.concurrent import execute_concurrent_with_args

from statsphere.replay import odds_model

STATS = ["shots", "shots_on_target", "passes", "fouls", "corners", "yellow_cards", "red_cards"]
ON_TARGET = {"Goal", "Saved", "Saved To Post", "Saved to Post"}
RED_CARDS = {"Red Card", "Second Yellow"}
OUTCOME_KEYS = ["dribble", "duel", "interception", "ball_receipt", "goalkeeper", "50_50", "clearance"]


def event_type(ev: dict) -> str:
    return ev["type"]["name"]


def outcome(ev: dict):
    kind = event_type(ev)
    if kind == "Shot":
        return ev["shot"]["outcome"]["name"]
    if kind == "Pass":
        return ev["pass"].get("outcome", {}).get("name", "Complete")
    for key in OUTCOME_KEYS:
        if isinstance(ev.get(key), dict) and "outcome" in ev[key]:
            return ev[key]["outcome"]["name"]
    return card(ev)


def card(ev: dict):
    for key in ("foul_committed", "bad_behaviour"):
        if isinstance(ev.get(key), dict) and "card" in ev[key]:
            return ev[key]["card"]["name"]
    return None


def xg(ev: dict):
    if event_type(ev) == "Shot":
        return float(ev["shot"].get("statsbomb_xg", 0.0))
    return None


def team_id(ev: dict):
    return str(ev["team"]["id"]) if "team" in ev else None


def player(ev: dict):
    if "player" in ev:
        return str(ev["player"]["id"]), ev["player"]["name"]
    return None, None


def end_location(ev: dict):
    for key in ("shot", "pass", "carry"):
        if isinstance(ev.get(key), dict) and "end_location" in ev[key]:
            loc = ev[key]["end_location"]
            return float(loc[0]), float(loc[1])
    return None, None


def goal_team(ev: dict):
    kind = event_type(ev)
    if kind == "Shot" and ev["period"] < 5 and ev["shot"]["outcome"]["name"] == "Goal":
        return team_id(ev)
    if kind == "Own Goal For":
        return team_id(ev)
    return None


def red_card_team(ev: dict):
    return team_id(ev) if card(ev) in RED_CARDS else None


def details(ev: dict) -> dict:
    info = {"play_pattern": ev.get("play_pattern", {}).get("name", "")}
    kind = event_type(ev)
    if kind == "Pass":
        p = ev["pass"]
        if "type" in p:
            info["pass_type"] = p["type"]["name"]
        if "recipient" in p:
            info["recipient"] = p["recipient"]["name"]
        if p.get("goal_assist"):
            info["goal_assist"] = "true"
    if kind == "Shot":
        s = ev["shot"]
        info["shot_type"] = s.get("type", {}).get("name", "")
        info["body_part"] = s.get("body_part", {}).get("name", "")
        if "key_pass_id" in s:
            info["key_pass_id"] = s["key_pass_id"]
    if kind == "Substitution":
        info["replacement"] = ev["substitution"]["replacement"]["name"]
        info["replacement_id"] = str(ev["substitution"]["replacement"]["id"])
    found = card(ev)
    if found:
        info["card"] = found
    return {k: v for k, v in info.items() if v}


def stat_increments(ev: dict) -> list:
    tid = team_id(ev)
    if tid is None:
        return []
    kind = event_type(ev)
    out = []
    if kind == "Shot" and ev["period"] < 5:
        out.append((tid, "shots"))
        if ev["shot"]["outcome"]["name"] in ON_TARGET:
            out.append((tid, "shots_on_target"))
    elif kind == "Pass":
        out.append((tid, "passes"))
        if ev["pass"].get("type", {}).get("name") == "Corner":
            out.append((tid, "corners"))
    elif kind == "Foul Committed":
        out.append((tid, "fouls"))
    found = card(ev)
    if found == "Yellow Card":
        out.append((tid, "yellow_cards"))
    elif found in RED_CARDS:
        out.append((tid, "red_cards"))
    return out


def sort_events(events: list) -> list:
    return sorted(events, key=lambda e: (e["period"], e["index"]))


def final_stats(match: dict, events: list) -> dict:
    home, away = match["home_team"]["team_id"], match["away_team"]["team_id"]
    stats = {home: defaultdict(float), away: defaultdict(float)}
    goals = {home: 0, away: 0}
    for ev in events:
        for tid, name in stat_increments(ev):
            if tid in stats:
                stats[tid][name] += 1
        g = goal_team(ev)
        if g in goals:
            goals[g] += 1
        value = xg(ev)
        if value is not None and ev["period"] < 5 and team_id(ev) in stats:
            stats[team_id(ev)]["xg"] += value
    total_passes = stats[home]["passes"] + stats[away]["passes"] or 1

    def side(tid):
        s = stats[tid]
        result = {name: int(s[name]) for name in STATS}
        result["xg"] = round(s["xg"], 2)
        result["pass_share"] = round(s["passes"] / total_passes, 2)
        return result

    return {"home_score": goals[home], "away_score": goals[away], "home": side(home), "away": side(away)}


def minute_states(match: dict, events: list) -> list:
    home, away = match["home_team"]["team_id"], match["away_team"]["team_id"]
    last_minute = max(ev["minute"] for ev in events)
    by_minute = defaultdict(list)
    for ev in events:
        by_minute[ev["minute"]].append(ev)
    state = {"home_goals": 0, "away_goals": 0, "home_reds": 0, "away_reds": 0}
    states = []
    for minute in range(0, last_minute + 1):
        for ev in by_minute.get(minute, []):
            g = goal_team(ev)
            if g == home:
                state["home_goals"] += 1
            elif g == away:
                state["away_goals"] += 1
            r = red_card_team(ev)
            if r == home:
                state["home_reds"] += 1
            elif r == away:
                state["away_reds"] += 1
        states.append((minute + 1, dict(state)))
    return states


class CassandraMatchWriter:
    def __init__(self, session, season_id: str):
        self.session = session
        self.season_id = season_id
        self.t1 = session.prepare(
            "INSERT INTO events_by_match (match_id, period, event_index, event_id, minute, second, event_type, "
            "team_id, team_name, player_id, player_name, location_x, location_y, outcome, xg, details, emitted_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
        self.t2 = session.prepare(
            "INSERT INTO events_by_match_type (match_id, event_type, period, event_index, minute, team_id, "
            "player_id, player_name, location_x, location_y, end_x, end_y, outcome, xg) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
        self.t3 = session.prepare(
            "INSERT INTO events_by_player_season (player_id, season_id, match_date, match_id, event_index, "
            "minute, event_type, outcome, xg, opponent) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
        self.t4 = session.prepare(
            "INSERT INTO match_state (match_id, home_team, away_team, home_score, away_score, period, minute, "
            "second, status, replay_speed, last_event_index, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
        self.t5 = session.prepare(
            "UPDATE team_stats_by_match SET value = value + ? WHERE match_id = ? AND team_id = ? AND stat_name = ?")
        self.t6 = session.prepare(
            "INSERT INTO scoreboard_by_date (match_date, kickoff, match_id, home_team, away_team, home_score, "
            "away_score, minute, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)")
        self.t7 = session.prepare(
            "INSERT INTO odds_by_match_market (match_id, market, match_minute, selection, odds, implied_prob, "
            "is_simulated, emitted_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
        self.t8 = session.prepare(
            "INSERT INTO odds_latest_by_match (match_id, market, selection, odds, match_minute, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)")

    def event_rows(self, match: dict, ev: dict, emitted_at):
        mid = match["_id"]
        tid = team_id(ev)
        pid, pname = player(ev)
        loc = ev.get("location") or [None, None]
        x, y = (float(loc[0]), float(loc[1])) if loc[0] is not None else (None, None)
        ex, ey = end_location(ev)
        kind = event_type(ev)
        result = outcome(ev)
        value = xg(ev)
        team_name = ev["team"]["name"] if "team" in ev else None
        t1 = (mid, ev["period"], ev["index"], uuid.UUID(ev["id"]), ev["minute"], ev["second"], kind, tid,
              team_name, pid, pname, x, y, result, value, details(ev), emitted_at)
        t2 = (mid, kind, ev["period"], ev["index"], ev["minute"], tid, pid, pname, x, y, ex, ey, result, value)
        t3 = None
        if pid is not None:
            home = match["home_team"]
            opponent = match["away_team"]["name"] if tid == home["team_id"] else home["name"]
            t3 = (pid, self.season_id, match["kickoff"].date(), mid, ev["index"], ev["minute"], kind, result,
                  value, opponent)
        return t1, t2, t3

    def write_events(self, match: dict, events: list, emitted_at=None, concurrency: int = 32) -> int:
        rows1, rows2, rows3 = [], [], []
        for ev in events:
            at = emitted_at or match["kickoff"] + timedelta(minutes=ev["minute"], seconds=ev["second"])
            t1, t2, t3 = self.event_rows(match, ev, at)
            rows1.append(t1)
            rows2.append(t2)
            if t3:
                rows3.append(t3)
        for statement, rows in ((self.t1, rows1), (self.t2, rows2), (self.t3, rows3)):
            execute_concurrent_with_args(self.session, statement, rows, concurrency=concurrency,
                                         raise_on_first_error=True)
        return len(rows1) + len(rows2) + len(rows3)

    def add_stats(self, match_id: str, counts: dict) -> None:
        params = [(int(n), match_id, tid, name) for (tid, name), n in counts.items() if n]
        execute_concurrent_with_args(self.session, self.t5, params, concurrency=32, raise_on_first_error=True)

    def write_state(self, match: dict, home_score: int, away_score: int, period: int, minute: int, second: int,
                    status: str, replay_speed, last_event_index, updated_at) -> None:
        self.session.execute(self.t4, (match["_id"], match["home_team"]["name"], match["away_team"]["name"],
                                       home_score, away_score, period, minute, second, status, replay_speed,
                                       last_event_index, updated_at))
        self.session.execute(self.t6, (match["kickoff"].date(), match["kickoff"], match["_id"],
                                       match["home_team"]["name"], match["away_team"]["name"], home_score,
                                       away_score, minute, status))

    def odds_rows(self, match_id: str, minute: int, odds: dict, probs: dict, simulated: bool, emitted_at):
        history, latest = [], []
        for market, selections in odds.items():
            for selection, price in selections.items():
                p = probs[market][selection] if probs else 1.0 / price
                history.append((match_id, market, minute, selection, Decimal(str(price)), float(p), simulated,
                                emitted_at))
                latest.append((match_id, market, selection, Decimal(str(price)), minute, emitted_at))
        return history, latest

    def write_odds(self, history: list, latest: list) -> None:
        execute_concurrent_with_args(self.session, self.t7, history, concurrency=32, raise_on_first_error=True)
        execute_concurrent_with_args(self.session, self.t8, latest, concurrency=16, raise_on_first_error=True)


def pre_match_odds(match: dict) -> dict:
    return {m["k"]: {s["sel"]: s["odds"] for s in m["selections"]} for m in match["markets"]}


def simulate_odds_history(match: dict, states: list) -> list:
    rates = match["goal_rates"]
    history = []
    for minute, s in states:
        probs = odds_model.probabilities(rates["home"], rates["away"], minute, s["home_goals"], s["away_goals"],
                                         s["home_reds"], s["away_reds"])
        history.append((minute, odds_model.odds_from_probabilities(probs), probs))
    return history
