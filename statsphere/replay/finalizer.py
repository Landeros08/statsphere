import sys
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal

from bson.decimal128 import Decimal128
from pymongo import UpdateOne

from statsphere.config import settings
from statsphere.connections import cassandra_conn, dgraph_conn, mongo_conn
from statsphere.loading import download_statsbomb, load_history, load_texts
from statsphere.loading.dgraph_bulk import literal
from statsphere.replay import match_events, match_report, settlement
from statsphere.sync import outbox


def stats_from_cassandra(match: dict) -> dict:
    session = cassandra_conn.get_session()
    mid = match["_id"]
    home, away = match["home_team"]["team_id"], match["away_team"]["team_id"]
    state = session.execute("SELECT home_score, away_score FROM match_state WHERE match_id = %s", (mid,)).one()
    counts = {home: defaultdict(int), away: defaultdict(int)}
    for row in session.execute("SELECT team_id, stat_name, value FROM team_stats_by_match WHERE match_id = %s", (mid,)):
        if row.team_id in counts:
            counts[row.team_id][row.stat_name] = row.value
    xg = {home: 0.0, away: 0.0}
    for row in session.execute("SELECT team_id, xg FROM events_by_match_type WHERE match_id = %s AND event_type = 'Shot'", (mid,)):
        if row.team_id in xg:
            xg[row.team_id] += row.xg or 0.0
    total_passes = (counts[home]["passes"] + counts[away]["passes"]) or 1

    def side(tid):
        result = {name: int(counts[tid][name]) for name in match_events.STATS}
        result["xg"] = round(xg[tid], 2)
        result["pass_share"] = round(counts[tid]["passes"] / total_passes, 2)
        return result

    return {"home_score": state.home_score, "away_score": state.away_score, "home": side(home), "away": side(away)}


def settle_mongo(match: dict, home_goals: int, away_goals: int) -> list:
    db = mongo_conn.get_db()
    mid = match["_id"]
    for market, winner in settlement.winning_selections(home_goals, away_goals).items():
        db.betslips.update_many(
            {"status": "pending", "selections.match_id": mid},
            {"$set": {"selections.$[leg].result": "won"}},
            array_filters=[{"leg.match_id": mid, "leg.market": market, "leg.selection": winner}])
    db.betslips.update_many(
        {"status": "pending", "selections.match_id": mid},
        {"$set": {"selections.$[leg].result": "lost"}},
        array_filters=[{"leg.match_id": mid, "leg.result": "pending"}])

    now = datetime.now(timezone.utc)
    settled = []
    for slip in db.betslips.find({"status": "pending", "selections.match_id": mid}):
        status = settlement.slip_status([leg["result"] for leg in slip["selections"]])
        if status == "pending":
            continue
        payout = slip["potential_return"] if status == "won" else Decimal128("0.00")
        changed = db.betslips.update_one({"_id": slip["_id"], "status": "pending"},
                                         {"$set": {"status": status, "settled_at": now, "payout": payout}})
        if changed.modified_count != 1:
            continue
        inc = {f"stats.slips_{status}": 1}
        if status == "won":
            inc["balance"] = payout
            inc["stats.total_returned"] = payout
        db.users.update_one({"_id": slip["user_id"]},
                            {"$inc": inc, "$pull": {"active_slips": {"slip_id": slip["_id"]}}})
        settled.append((slip["_id"], status))
    return settled


@outbox.handler("finalize_dgraph")
def update_dgraph(match_id: str, payload: dict) -> None:
    match = mongo_conn.get_db().matches.find_one({"_id": match_id})
    fs = match["final_stats"]
    winners = settlement.winning_selections(fs["home_score"], fs["away_score"])
    picks = dgraph_conn.query(
        f'{{ m(func: eq(match_id, "{match_id}")) {{ picks: ~on_match {{ uid market selection }} }} }}')
    lines = []
    for m in picks.get("m", []):
        for p in m.get("picks", []):
            result = "won" if winners.get(p["market"]) == p["selection"] else "lost"
            lines.append(f'<{p["uid"]}> <result> {literal(result)} .')
    settled = list(mongo_conn.get_db().betslips.find(
        {"selections.match_id": match_id, "status": {"$in": ["won", "lost"]}}, {"status": 1}))
    for start in range(0, len(settled), 200):
        part = settled[start:start + 200]
        ids = ", ".join(f'"{s["_id"]}"' for s in part)
        found = dgraph_conn.query(f"{{ q(func: eq(slip_id, [{ids}])) {{ uid slip_id }} }}")
        status = {s["_id"]: s["status"] for s in part}
        for node in found.get("q", []):
            lines.append(f'<{node["uid"]}> <outcome> {literal(status[node["slip_id"]])} .')
    if lines:
        txn = dgraph_conn.get_client().txn()
        txn.mutate(set_nquads="\n".join(lines), commit_now=True)


@outbox.handler("finalize_chroma")
def update_chroma(match_id: str, payload: dict) -> None:
    db = mongo_conn.get_db()
    match = db.matches.find_one({"_id": match_id})
    events = match_events.sort_events(download_statsbomb.read_events(match_id))
    names = {p["player_id"]: p["name"] for side in ("home", "away") for p in match["lineups"][side]}
    load_texts.upsert("match_reports", match_report.build_chunks(match, events, match["final_stats"], names))
    player_ids = [p["player_id"] for side in ("home", "away") for p in match["lineups"][side]]
    records = [r for r in (load_texts.player_record(p) for p in db.players.find({"_id": {"$in": player_ids}})) if r]
    load_texts.upsert("player_profiles", records)


def update_player_stats(match: dict) -> int:
    db = mongo_conn.get_db()
    mid = match["_id"]
    events = match_events.sort_events(download_statsbomb.read_events(mid))
    totals = defaultdict(lambda: defaultdict(float))
    load_history._player_totals(events, load_history._minutes_played(download_statsbomb.read_lineups(mid), events),
                                totals)
    season = settings.statsbomb_season_id
    ops = []
    for pid, t in totals.items():
        doc = load_history.season_stats_doc(season, t)
        inc = {f"season_stats.$[s].{k}": v for k, v in doc.items() if k != "season_id"}
        ops.append(UpdateOne({"_id": pid, "season_stats.season_id": season}, {"$inc": inc},
                             array_filters=[{"s.season_id": season}]))
        ops.append(UpdateOne({"_id": pid, "season_stats.season_id": {"$ne": season}},
                             {"$push": {"season_stats": doc}}))
    if ops:
        db.players.bulk_write(ops, ordered=True)
    return len(totals)


def finalize(match_id: str) -> dict:
    db = mongo_conn.get_db()
    match = db.matches.find_one({"_id": match_id})
    if match is None:
        raise RuntimeError(f"Match {match_id} does not exist")
    if match.get("final_stats"):
        return {"match_id": match_id, "already_finalized": True}
    stats = stats_from_cassandra(match)
    now = datetime.now(timezone.utc)
    db.matches.update_one({"_id": match_id}, {"$set": {"status": "finished", "final_stats": stats,
                                                       "replay.finished_at": now, "replay.command": "done"}})
    settled = settle_mongo(match, stats["home_score"], stats["away_score"])
    players = update_player_stats(match)
    dgraph_ok = outbox.run_or_enqueue("dgraph", "finalize_dgraph", match_id)
    chroma_ok = outbox.run_or_enqueue("chroma", "finalize_chroma", match_id)
    return {"match_id": match_id, "score": f"{stats['home_score']}-{stats['away_score']}",
            "slips_settled": len(settled), "won": sum(1 for _, s in settled if s == "won"),
            "players_updated": players, "dgraph": "ok" if dgraph_ok else "queued in sync_outbox",
            "chroma": "ok" if chroma_ok else "queued in sync_outbox"}


if __name__ == "__main__":
    print(finalize(sys.argv[1]))
