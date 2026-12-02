from datetime import datetime, time, timedelta, timezone

from statsphere.config import settings
from statsphere.connections import mongo_conn
from statsphere.loading import dgraph_bulk, download_statsbomb, load_odds


def _kickoff_time(sb_match: dict) -> time:
    hh, mm = sb_match["kick_off"].split(":")[:2]
    return time(int(hh), int(mm), tzinfo=timezone.utc)


def _original(sb_match: dict) -> datetime:
    return datetime.combine(datetime.fromisoformat(sb_match["match_date"]).date(), _kickoff_time(sb_match))


def schedule(sb_matches: list, finished_count: int, now: datetime) -> list:
    ordered = sorted(sb_matches, key=lambda m: (m["match_date"], m["kick_off"]))
    finished_count = max(0, min(finished_count, len(ordered)))
    today = now.date()
    plan = []
    for i, m in enumerate(ordered):
        if i < finished_count:
            day = today - timedelta(days=finished_count - i)
            status = "finished"
        else:
            day = today + timedelta(days=i - finished_count + 1)
            status = "scheduled"
        plan.append((m, datetime.combine(day, _kickoff_time(m)), status))
    return plan


def _display_name(entry: dict) -> str:
    return entry.get("player_nickname") or entry["player_name"]


def build(finished_count: int, now: datetime) -> dict:
    comp = download_statsbomb.read_competition()
    cid, sid = settings.statsbomb_competition_id, settings.statsbomb_season_id
    competition_key = f"{cid}_{sid}"
    odds_rows = load_odds.read_rows()

    teams, players, matches, names, scores = {}, {}, [], {}, {}
    for sb, kickoff, status in schedule(download_statsbomb.read_matches(), finished_count, now):
        mid = str(sb["match_id"])
        home_id, away_id = str(sb["home_team"]["home_team_id"]), str(sb["away_team"]["away_team_id"])
        for tid, name, country in ((home_id, sb["home_team"]["home_team_name"], sb["home_team"]["country"]["name"]),
                                   (away_id, sb["away_team"]["away_team_name"], sb["away_team"]["country"]["name"])):
            teams.setdefault(tid, {"_id": tid, "name": name, "name_lower": name.lower(), "country": country,
                                   "competitions": [competition_key], "squad": []})
        lineup_doc = {"home": [], "away": []}
        for team_lineup in download_statsbomb.read_lineups(mid):
            tid = str(team_lineup["team_id"])
            side = "home" if tid == home_id else "away"
            for entry in team_lineup["lineup"]:
                pid = str(entry["player_id"])
                position = entry["positions"][0]["position"] if entry["positions"] else "Substitute"
                names[pid] = _display_name(entry)
                lineup_doc[side].append({"player_id": pid, "name": _display_name(entry), "position": position,
                                         "jersey": entry.get("jersey_number"),
                                         "starter": bool(entry["positions"]) and entry["positions"][0].get("start_reason") == "Starting XI"})
                current = players.get(pid)
                if current is not None and not entry["positions"]:
                    continue
                players[pid] = {
                    "_id": pid,
                    "name": _display_name(entry),
                    "name_lower": _display_name(entry).lower(),
                    "full_name": entry["player_name"],
                    "team_id": tid,
                    "team_name": teams[tid]["name"],
                    "position": position,
                    "nationality": (entry.get("country") or {}).get("name"),
                    "jersey": entry.get("jersey_number"),
                    "season_stats": [],
                }
        odds = load_odds.markets_for(sb, odds_rows)
        scores[mid] = (sb["home_score"], sb["away_score"])
        matches.append({
            "_id": mid,
            "competition": {"competition_id": cid, "season_id": sid, "name": comp["competition_name"]},
            "matchweek": sb.get("match_week"),
            "kickoff": kickoff,
            "original_date": _original(sb),
            "status": status,
            "venue": (sb.get("stadium") or {}).get("name"),
            "referee": (sb.get("referee") or {}).get("name"),
            "home_team": {"team_id": home_id, "name": teams[home_id]["name"]},
            "away_team": {"team_id": away_id, "name": teams[away_id]["name"]},
            "team_ids": [home_id, away_id],
            "lineups": lineup_doc,
            "markets": odds["markets"],
            "odds_source": odds["odds_source"],
            "goal_rates": odds["goal_rates"],
            "final_stats": None,
            "replay": {"source_file": f"events/{mid}.json"},
        })

    for p in players.values():
        teams[p["team_id"]]["squad"].append({"player_id": p["_id"], "name": p["name"], "position": p["position"]})

    competition = {
        "_id": competition_key,
        "competition_id": cid,
        "season_id": sid,
        "name": comp["competition_name"],
        "season_name": comp["season_name"],
        "country": comp["country_name"],
        "matches_available": len(matches),
    }
    return {"competition": competition, "teams": teams, "players": players, "matches": matches, "names": names,
            "scores": scores}


def write_mongo(catalog: dict) -> dict:
    db = mongo_conn.get_db()
    db.competitions.insert_one(catalog["competition"])
    db.teams.insert_many(list(catalog["teams"].values()))
    db.players.insert_many(list(catalog["players"].values()))
    db.matches.insert_many(catalog["matches"])
    return {"competitions": 1, "teams": len(catalog["teams"]), "players": len(catalog["players"]),
            "matches": len(catalog["matches"])}


def write_dgraph(catalog: dict) -> dict:
    team_nodes = [(tid, "Team", {"team_id": tid, "team_name": t["name"]}) for tid, t in catalog["teams"].items()]
    team_uids = dgraph_bulk.create_nodes(team_nodes)
    match_nodes = [(m["_id"], "Match", {"match_id": m["_id"], "kickoff": m["kickoff"]}) for m in catalog["matches"]]
    match_uids = dgraph_bulk.create_nodes(match_nodes)
    edges = []
    for m in catalog["matches"]:
        edges.append((match_uids[m["_id"]], "home", team_uids[m["home_team"]["team_id"]]))
        edges.append((match_uids[m["_id"]], "away", team_uids[m["away_team"]["team_id"]]))
    dgraph_bulk.add_edges(edges)
    return {"team_uids": team_uids, "match_uids": match_uids}
