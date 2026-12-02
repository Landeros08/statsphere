import re
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from statsphere import evidence
from statsphere.queries import cassandra_queries, mongo_queries
from tests.helpers import ok, ts

TEST_USER = re.compile(r"^t[0-9a-f]{5}_")


def money(value) -> float:
    return float(value.to_decimal()) if hasattr(value, "to_decimal") else float(value)


def seeded_users_by(db, match: dict, limit: int = 200) -> list:
    rows = db.betslips.aggregate([{"$match": match}, {"$group": {"_id": "$user_id", "username": {"$first": "$username"},
                                                                 "n": {"$sum": 1}}}, {"$sort": {"n": -1, "_id": 1}},
                                  {"$limit": limit}])
    return [r for r in rows if not TEST_USER.match(r["username"])]


def place(api, user_id: str, legs: list, stake=50):
    return api.post("/betslips", {"user_id": user_id, "stake": stake, "selections": legs})


def test_fr23_place_slip(api, db, dq, cass, plan, new_user, finished_match):
    user = new_user("slip")
    legs = [{"match_id": m["_id"], "market": "1X2", "selection": "HOME"} for m in plan["betting"]]
    slip = ok(place(api, user["_id"], legs), 201)
    assert slip["type"] == "parlay" and slip["status"] == "pending" and len(slip["selections"]) == 3
    doc = db.users.find_one({"_id": user["_id"]})
    assert money(doc["balance"]) == 950.0
    assert [s["slip_id"] for s in doc["active_slips"]] == [slip["_id"]]
    bucket = cassandra_queries.hour_bucket(ts(slip["placed_at"]))
    for match in plan["betting"]:
        rows = cass.execute("SELECT slip_id, selection FROM predictions_by_match WHERE match_id = %s AND hour_bucket = %s",
                            (match["_id"], bucket))
        assert [r.selection for r in rows if r.slip_id == slip["_id"]] == ["HOME"]
    node = dq("query q($s: string) { q(func: eq(slip_id, $s)) { outcome picks: count(has_pick) "
              "author: ~made { user_id } } }", {"$s": slip["_id"]})["q"]
    assert len(node) == 1 and node[0]["picks"] == 3 and node[0]["outcome"] == "pending"
    assert node[0]["author"][0]["user_id"] == user["_id"]
    six = [{"match_id": m["_id"], "market": "1X2", "selection": "HOME"} for m in db.matches.find().limit(6)]
    assert place(api, user["_id"], six).status_code == 400
    assert place(api, user["_id"], legs[:1], stake=5000).status_code == 400
    started = [{"match_id": finished_match["_id"], "market": "1X2", "selection": "HOME"}]
    assert place(api, user["_id"], started).status_code == 400
    doc = db.users.find_one({"_id": user["_id"]})
    assert money(doc["balance"]) == 950.0 and len(doc["active_slips"]) == 1
    assert db.betslips.count_documents({"user_id": user["_id"]}) == 1


def test_fr24_active_slips(api, db):
    candidates = [u for u in seeded_users_by(db, {"status": "pending"}) if u["n"] <= 20]
    assert candidates, "no seeded user with pending slips"
    user = candidates[0]
    active = ok(api.get(f"/users/{user['_id']}/slips/active"))
    pending = {s["_id"] for s in db.betslips.find({"user_id": user["_id"], "status": "pending"}, {"_id": 1})}
    assert len(active) == user["n"] == len(pending)
    assert {s["slip_id"] for s in active} == pending


def test_fr25_history(api, db):
    user = seeded_users_by(db, {"status": "lost"}, 1)[0]
    lost = list(db.betslips.find({"user_id": user["_id"], "status": "lost"}).sort("placed_at", -1))
    date_from, date_to = lost[-1]["placed_at"].date().isoformat(), lost[0]["placed_at"].date().isoformat()
    pages = [ok(api.get(f"/users/{user['_id']}/slips", status="lost", **{"from": date_from, "to": date_to}, page=p))
             for p in (1, 2)]
    first, second = pages[0]["slips"], pages[1]["slips"]
    assert len(first) == min(20, len(lost)) and len(second) == min(20, max(len(lost) - 20, 0))
    rows = first + second
    assert all(r["status"] == "lost" for r in rows)
    assert all(date_from <= ts(r["placed_at"]).date().isoformat() <= date_to for r in rows)
    stamps = [ts(r["placed_at"]) for r in rows]
    assert stamps == sorted(stamps, reverse=True)
    assert not {r["_id"] for r in first} & {r["_id"] for r in second}
    assert [r["_id"] for r in rows] == [s["_id"] for s in lost[:40]]
    plan = evidence.summarize(evidence.explain_find(
        "betslips", mongo_queries.slip_history_filter(user["_id"], "lost"), {"placed_at": -1}, limit=20))
    assert "i5_user_status_placed" in plan["indexes"] and "SORT" not in plan["stages"]
    assert api.get(f"/users/{user['_id']}/slips", status="void").status_code == 400


def test_fr26_settlement(db, dq, replayed):
    mid = replayed["match"]["_id"]
    assert len(replayed["pending_before"]) >= 2
    assert db.betslips.count_documents({"selections": {"$elemMatch": {"match_id": mid, "result": "pending"}}}) == 0
    slips = list(db.betslips.find({"_id": {"$in": replayed["pending_before"]}}))
    for slip in slips:
        if slip["status"] == "won":
            assert money(slip["payout"]) == money(slip["potential_return"])
        if slip["status"] == "lost":
            assert money(slip["payout"]) == 0
    bettor = db.users.find_one({"_id": replayed["bettor"]["_id"]})
    mine = db.betslips.find_one({"_id": replayed["slip"]["_id"]})
    assert mine["status"] == "won"
    assert money(bettor["balance"]) == round(1000 - 50 + money(mine["potential_return"]), 2)
    assert bettor["active_slips"] == []
    ids = ", ".join(f'"{s["_id"]}"' for s in slips)
    nodes = dq(f"{{ q(func: eq(slip_id, [{ids}])) {{ slip_id outcome }} }}")["q"]
    status = {s["_id"]: s["status"] for s in slips}
    assert len(nodes) == len(slips)
    assert all(n["outcome"] == status[n["slip_id"]] for n in nodes)


def test_fr27_prediction_feed(api, plan, new_user):
    match = plan["betting"][1]
    placed = []
    for i in range(3):
        time.sleep(1.1)
        user = new_user(f"feed{i}")
        placed.append(ok(place(api, user["_id"], [{"match_id": match["_id"], "market": "BTTS", "selection": "YES"}],
                                stake=10), 201)["_id"])
    feed = ok(api.get(f"/matches/{match['_id']}/predictions/feed"))
    assert [r["slip_id"] for r in feed[:3]] == list(reversed(placed))
    stamps = [ts(r["placed_at"]) for r in feed]
    assert stamps == sorted(stamps, reverse=True)
    later = cassandra_queries.prediction_feed(match["_id"], 20, datetime.now(timezone.utc) + timedelta(hours=1))
    assert set(placed) <= {r["slip_id"] for r in later}


def test_fr28_dashboard(api, db):
    user = seeded_users_by(db, {"status": {"$in": ["won", "lost"]}}, 1)[0]
    settled = list(db.betslips.find({"user_id": user["_id"], "status": {"$in": ["won", "lost"]}}))
    staked = sum(money(s["stake"]) for s in settled)
    returned = sum(money(s["payout"]) for s in settled)
    won = sum(1 for s in settled if s["status"] == "won")
    picks, hits = defaultdict(int), defaultdict(int)
    for s in settled:
        for leg in s["selections"]:
            picks[leg["market"]] += 1
            hits[leg["market"]] += leg["result"] == "won"
    dash = ok(api.get(f"/users/{user['_id']}/dashboard"))
    overall = dash["overall"]
    assert overall["slips"] == len(settled) and overall["won"] == won
    assert abs(overall["win_rate"] - won / len(settled)) < 1e-9
    assert abs(overall["profit"] - (returned - staked)) < 0.01
    assert abs(overall["roi"] - (returned - staked) / staked) < 1e-6
    assert {m["market"]: (m["picks"], m["hits"]) for m in dash["by_market"]} == {k: (picks[k], hits[k]) for k in picks}
    assert all(abs(m["hit_rate"] - m["hits"] / m["picks"]) < 1e-9 for m in dash["by_market"])
    assert dash["pending"] == len(db.users.find_one({"_id": user["_id"]})["active_slips"])


def test_fr29_leaderboard(api, db):
    since = datetime.now(timezone.utc) - timedelta(days=30)
    totals = defaultdict(lambda: [0, 0.0, 0.0])
    for s in db.betslips.find({"status": {"$in": ["won", "lost"]}, "settled_at": {"$gte": since}},
                              {"user_id": 1, "stake": 1, "payout": 1}):
        t = totals[s["user_id"]]
        t[0] += 1
        t[1] += money(s["stake"])
        t[2] += money(s["payout"])
    active = {u["_id"] for u in db.users.find({"status": "active"}, {"_id": 1})}
    roi = {uid: (t[2] - t[1]) / t[1] for uid, t in totals.items()}
    eligible = sorted((uid for uid, t in totals.items() if t[0] >= 10 and uid in active), key=lambda u: -roi[u])
    board = ok(api.get("/leaderboard"))
    assert len(board) == min(20, len(eligible)) > 0
    assert [round(r["roi"], 6) for r in board] == [round(roi[u], 6) for u in eligible[:len(board)]]
    for row in board:
        assert row["slips"] == totals[row["user_id"]][0] >= 10 and row["user_id"] in active
    few = {uid for uid, t in totals.items() if t[0] < 10}
    inactive = {u["_id"] for u in db.users.find({"status": "inactive"}, {"_id": 1})}
    assert not ({r["user_id"] for r in board} & (few | inactive))


def test_fr30_exposure(api, db, plan):
    mid = plan["betting"][0]["_id"]
    expected = defaultdict(lambda: [0, 0.0, 0.0])
    for slip in db.betslips.find({"status": "pending", "selections.match_id": mid}):
        for leg in slip["selections"]:
            if leg["match_id"] == mid:
                e = expected[(leg["market"], leg["selection"])]
                e[0] += 1
                e[1] += money(slip["stake"])
                e[2] += money(slip["potential_return"])
    rows = ok(api.get(f"/admin/matches/{mid}/exposure"))
    got = {(r["market"], r["selection"]): r for r in rows}
    assert set(got) == set(expected) and rows
    for key, (count, stake, liability) in expected.items():
        assert got[key]["slips"] == count
        assert abs(got[key]["total_stake"] - stake) < 0.01 and abs(got[key]["max_liability"] - liability) < 0.01
    stakes = [r["total_stake"] for r in rows]
    assert stakes == sorted(stakes, reverse=True)
    plan_info = evidence.summarize(evidence.explain_aggregate("betslips", mongo_queries.exposure_pipeline(mid)))
    assert "i6_pending_by_match" in plan_info["indexes"] and "COLLSCAN" not in plan_info["stages"]
