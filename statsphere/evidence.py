import json
import statistics
import sys
from datetime import datetime, timezone

from statsphere.config import PROJECT_ROOT, settings
from statsphere.connections import cassandra_conn, dgraph_conn, mongo_conn
from statsphere.queries import cassandra_queries, dgraph_queries, mongo_queries

OUT_FILE = PROJECT_ROOT / "tests" / "results" / "evidence.txt"


def _find_all(node, key: str, found: list) -> list:
    if isinstance(node, dict):
        for k, v in node.items():
            if k == key:
                found.append(v)
            elif k not in ("rejectedPlans", "allPlansExecution", "slotBasedPlan"):
                _find_all(v, key, found)
    elif isinstance(node, list):
        for v in node:
            _find_all(v, key, found)
    return found


def _plan_nodes(node, stages: list, indexes: list) -> None:
    if isinstance(node, dict):
        if "stage" in node:
            stages.append(node["stage"])
        if "indexName" in node:
            indexes.append(node["indexName"])
        for k, v in node.items():
            if k not in ("rejectedPlans", "slotBasedPlan"):
                _plan_nodes(v, stages, indexes)
    elif isinstance(node, list):
        for v in node:
            _plan_nodes(v, stages, indexes)


def summarize(explain: dict) -> dict:
    stages, indexes = [], []
    for plan in _find_all(explain, "winningPlan", []):
        _plan_nodes(plan, stages, indexes)
    stats = (_find_all(explain, "executionStats", []) or [{}])[0]
    return {"stages": stages, "indexes": sorted(set(indexes)), "n_returned": stats.get("nReturned"),
            "keys_examined": stats.get("totalKeysExamined"), "docs_examined": stats.get("totalDocsExamined"),
            "time_ms": stats.get("executionTimeMillis")}


def explain_find(collection: str, flt: dict, sort: dict = None, projection: dict = None, limit: int = None) -> dict:
    command = {"find": collection, "filter": flt}
    if sort:
        command["sort"] = sort
    if projection:
        command["projection"] = projection
    if limit:
        command["limit"] = limit
    return mongo_conn.get_db().command("explain", command, verbosity="executionStats")


def explain_aggregate(collection: str, pipeline: list) -> dict:
    return mongo_conn.get_db().command("explain", {"aggregate": collection, "pipeline": pipeline, "cursor": {}},
                                       verbosity="executionStats")


def cassandra_trace(cql: str, params: tuple) -> dict:
    session = cassandra_conn.get_session()
    result = session.execute(cassandra_queries._stmt(cql), params, trace=True)
    rows = list(result)
    trace = result.get_query_trace(max_wait_sec=10)
    events = [e.description for e in trace.events]
    return {"rows": len(rows), "duration_us": trace.duration.microseconds + trace.duration.seconds * 1_000_000,
            "events": events,
            "single_partition": sum(1 for e in events if "single-partition" in e.lower())}


def dgraph_latency(dql: str, variables: dict, runs: int = 5) -> dict:
    client = dgraph_conn.get_client()
    processing, total = [], []
    data = None
    for _ in range(runs):
        txn = client.txn(read_only=True)
        try:
            response = txn.query(dql, variables=variables)
            data = json.loads(response.json)
            processing.append(response.latency.processing_ns / 1e6)
            total.append(response.latency.total_ns / 1e6)
        finally:
            txn.discard()
    return {"runs": runs, "processing_ms": round(statistics.median(processing), 3),
            "total_ms": round(statistics.median(total), 3), "data": data}


def _mongo_items() -> list:
    db = mongo_conn.get_db()
    lost = list(db.betslips.aggregate([{"$match": {"status": "lost"}}, {"$group": {"_id": "$user_id", "n": {"$sum": 1}}},
                                       {"$sort": {"n": -1}}, {"$limit": 1}]))
    user_id = lost[0]["_id"] if lost else "u_none"
    busy = list(db.betslips.aggregate([{"$match": {"status": "pending"}}, {"$unwind": "$selections"},
                                       {"$group": {"_id": "$selections.match_id", "n": {"$sum": 1}}},
                                       {"$sort": {"n": -1}}, {"$limit": 1}]))
    match_id = busy[0]["_id"] if busy else "none"
    comp = {"competition.competition_id": settings.statsbomb_competition_id,
            "competition.season_id": settings.statsbomb_season_id, "status": "scheduled"}
    return [
        ("M4, FR-08", "matches by competition, season and status sorted by kickoff", "i3_competition_status_kickoff",
         lambda: explain_find("matches", comp, {"kickoff": 1}, {"lineups": 0, "goal_rates": 0})),
        ("P3, FR-10", "last 5 results of Bayer Leverkusen", "i4_team_kickoff",
         lambda: explain_aggregate("matches", mongo_queries.team_form_pipeline("904"))),
        ("M8, FR-25", f"lost slips of {user_id}, newest first, page 1", "i5_user_status_placed",
         lambda: explain_find("betslips", mongo_queries.slip_history_filter(user_id, "lost"), {"placed_at": -1},
                              limit=mongo_queries.PAGE_SIZE)),
        ("P4, FR-30", f"exposure of match {match_id}", "i6_pending_by_match",
         lambda: explain_aggregate("betslips", mongo_queries.exposure_pipeline(match_id))),
        ("M6, FR-12 teams", "teams whose name starts with bay", "i8_name_lower",
         lambda: explain_find("teams", {"name_lower": {"$regex": "^bay"}}, limit=10)),
        ("M6, FR-12 players", "players whose name starts with flo", "i8_name_lower",
         lambda: explain_find("players", {"name_lower": {"$regex": "^flo"}}, limit=10)),
    ]


def _winning_plan(explain: dict) -> dict:
    plans = _find_all(explain, "winningPlan", [])
    if not plans:
        return {}
    plan = plans[0]
    return plan.get("queryPlan", plan)


def collect() -> list:
    lines = [f"StatSphere optimization evidence, {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC", ""]
    db = mongo_conn.get_db()
    lines += ["MongoDB explain with executionStats", "=" * 40]
    for label, text, expected, run in _mongo_items():
        explain = run()
        s = summarize(explain)
        ok = expected in s["indexes"] and "COLLSCAN" not in s["stages"]
        lines += [f"{label}: {text}",
                  f"  stages: {' > '.join(reversed(s['stages']))}",
                  f"  index used: {', '.join(s['indexes']) or 'none'} (expected {expected}) -> {'OK' if ok else 'CHECK'}",
                  f"  nReturned {s['n_returned']}, totalKeysExamined {s['keys_examined']}, "
                  f"totalDocsExamined {s['docs_examined']}, executionTimeMillis {s['time_ms']}",
                  f"  SORT stage in plan: {'yes' if 'SORT' in s['stages'] else 'no'}",
                  "  winningPlan: " + json.dumps(_winning_plan(explain), default=str)[:1500], ""]

    lines += ["Cassandra query tracing", "=" * 40]
    finished = db.matches.find_one({"status": "finished"}, sort=[("kickoff", -1)])
    feed = cassandra_conn.get_session().execute("SELECT match_id, hour_bucket FROM predictions_by_match LIMIT 1").one()
    traces = [("C1, FR-15", f"timeline page of match {finished['_id']}",
               "SELECT period, event_index, minute, second, event_type, team_name, player_name, outcome, xg "
               "FROM events_by_match WHERE match_id = ? AND (period, event_index) > (?, ?) LIMIT ?",
               (finished["_id"], 0, -1, 50))]
    if feed:
        traces.append(("C9, FR-27", f"prediction feed of match {feed.match_id}, bucket {feed.hour_bucket:%Y-%m-%d %H:00}",
                       "SELECT placed_at, slip_id, user_id, username, market, selection, odds, stake "
                       "FROM predictions_by_match WHERE match_id = ? AND hour_bucket = ? LIMIT ?",
                       (feed.match_id, feed.hour_bucket, 20)))
    for label, text, cql, params in traces:
        t = cassandra_trace(cql, params)
        lines += [f"{label}: {text}", f"  rows {t['rows']}, coordinator duration {t['duration_us']} us, "
                  f"single-partition reads {t['single_partition']}", "  trace events:"]
        lines += [f"    {e}" for e in t["events"]]
        lines.append("")

    lines += ["Dgraph latency", "=" * 40]
    alex = db.users.find_one({"username": "alex_lnd"}) or db.users.find_one({"status": "active"})
    sched = db.matches.find_one({"status": "scheduled"}, sort=[("kickoff", 1)])
    target = sched or finished
    d6 = dgraph_latency(dgraph_queries.NETWORK_PICKS, {"$a": alex["_id"], "$m": target["_id"], "$k": "1X2"})
    groups = (d6["data"].get("by_selection") or [{}])[0].get("@groupby", [])
    lines += [f"D6, FR-35: network picks of {alex['username']} for match {target['_id']} market 1X2",
              "  path: User -follows-> User -follows-> User -made-> Prediction -has_pick-> Pick -on_match-> Match",
              f"  median of {d6['runs']} runs: processing {d6['processing_ms']} ms, total {d6['total_ms']} ms",
              f"  result: {json.dumps({g['selection']: g['count'] for g in groups})}", ""]
    return lines


def main() -> int:
    lines = collect()
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"Saved to {OUT_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
