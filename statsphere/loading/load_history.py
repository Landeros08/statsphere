from collections import defaultdict
from datetime import timedelta

from pymongo import UpdateOne

from statsphere.config import settings
from statsphere.connections import cassandra_conn, mongo_conn
from statsphere.loading import download_statsbomb
from statsphere.replay import match_events, match_report


def _clock(text: str) -> float:
    mm, ss = text.split(":")
    return int(mm) + int(ss) / 60.0


def _minutes_played(lineups: list, events: list) -> dict:
    last = max(events, key=lambda e: (e["period"], e["minute"], e["second"]))
    end = last["minute"] + last["second"] / 60.0
    minutes = {}
    for team in lineups:
        for entry in team["lineup"]:
            total = 0.0
            for pos in entry["positions"]:
                start = _clock(pos["from"])
                stop = _clock(pos["to"]) if pos.get("to") else end
                total += max(0.0, stop - start)
            if total > 0:
                minutes[str(entry["player_id"])] = total
    return minutes


def _player_totals(events: list, minutes: dict, totals: dict) -> None:
    for pid, value in minutes.items():
        totals[pid]["matches"] += 1
        totals[pid]["minutes"] += value
    for ev in events:
        if "player" not in ev:
            continue
        pid = str(ev["player"]["id"])
        kind = match_events.event_type(ev)
        if kind == "Shot" and ev["period"] < 5:
            totals[pid]["shots"] += 1
            totals[pid]["xg"] += match_events.xg(ev) or 0.0
            if ev["shot"]["outcome"]["name"] == "Goal":
                totals[pid]["goals"] += 1
        elif kind == "Pass":
            totals[pid]["passes"] += 1
            if ev["pass"].get("goal_assist"):
                totals[pid]["assists"] += 1
        found = match_events.card(ev)
        if found == "Yellow Card":
            totals[pid]["yellow"] += 1
        elif found in match_events.RED_CARDS:
            totals[pid]["red"] += 1


def season_stats_doc(season_id: str, t: dict) -> dict:
    return {
        "season_id": season_id,
        "matches": int(t["matches"]),
        "minutes": int(round(t["minutes"])),
        "goals": int(t["goals"]),
        "assists": int(t["assists"]),
        "shots": int(t["shots"]),
        "xg": round(t["xg"], 2),
        "passes": int(t["passes"]),
        "yellow": int(t["yellow"]),
        "red": int(t["red"]),
    }


def load(catalog: dict) -> dict:
    session = cassandra_conn.get_session()
    writer = match_events.CassandraMatchWriter(session, settings.statsbomb_season_id)
    db = mongo_conn.get_db()
    totals = defaultdict(lambda: defaultdict(float))
    chunks = []
    summary = {"finished": 0, "scheduled": 0, "event_rows": 0, "odds_rows": 0, "counter_updates": 0}

    for match in catalog["matches"]:
        mid = match["_id"]
        pre = match_events.pre_match_odds(match)
        pre_history, pre_latest = writer.odds_rows(mid, 0, pre, None, False, match["kickoff"] - timedelta(hours=1))

        if match["status"] == "scheduled":
            writer.write_state(match, 0, 0, 0, 0, 0, "scheduled", None, None, match["kickoff"] - timedelta(hours=1))
            writer.write_odds(pre_history, pre_latest)
            summary["scheduled"] += 1
            summary["odds_rows"] += len(pre_history)
            continue

        events = match_events.sort_events(download_statsbomb.read_events(mid))
        lineups = download_statsbomb.read_lineups(mid)
        summary["event_rows"] += writer.write_events(match, events)

        counts = defaultdict(int)
        for ev in events:
            for key in match_events.stat_increments(ev):
                counts[key] += 1
        writer.add_stats(mid, counts)
        summary["counter_updates"] += len(counts)

        stats = match_events.final_stats(match, events)
        expected = catalog["scores"][mid]
        if (stats["home_score"], stats["away_score"]) != expected:
            raise RuntimeError(f"Score from events does not match the official score for {mid}")
        last = events[-1]
        writer.write_state(match, stats["home_score"], stats["away_score"], last["period"], last["minute"],
                           last["second"], "finished", None, last["index"], match["kickoff"] + timedelta(minutes=115))

        history, latest = list(pre_history), []
        for minute, odds, probs in match_events.simulate_odds_history(match, match_events.minute_states(match, events)):
            rows, latest = writer.odds_rows(mid, minute, odds, probs, True, match["kickoff"] + timedelta(minutes=minute))
            history.extend(rows)
        writer.write_odds(history, latest)
        summary["odds_rows"] += len(history)

        match["final_stats"] = stats
        db.matches.update_one({"_id": mid}, {"$set": {"final_stats": stats}})
        _player_totals(events, _minutes_played(lineups, events), totals)
        chunks.extend(match_report.build_chunks(match, events, stats, catalog["names"]))
        summary["finished"] += 1
        print(f"\r  Finished matches loaded: {summary['finished']}", end="", flush=True)
    print()

    updates, season_stats = [], {}
    for pid, t in totals.items():
        if pid not in catalog["players"]:
            continue
        doc = season_stats_doc(settings.statsbomb_season_id, t)
        season_stats[pid] = doc
        catalog["players"][pid]["season_stats"] = [doc]
        updates.append(UpdateOne({"_id": pid}, {"$set": {"season_stats": [doc]}}))
    if updates:
        db.players.bulk_write(updates, ordered=False)
    summary["players_with_stats"] = len(updates)
    return {"summary": summary, "report_chunks": chunks, "season_stats": season_stats}
