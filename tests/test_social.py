import time
from datetime import datetime, timezone

from statsphere.queries import cassandra_queries, dgraph_queries
from tests.helpers import ok, ts
from tests.test_predictions import place, seeded_users_by


def follow(api, a, b):
    return ok(api.post(f"/users/{a['_id']}/follow/{b['_id']}"))


def counters(db, user_id: str) -> tuple:
    stats = db.users.find_one({"_id": user_id})["stats"]
    return stats["following_count"], stats["followers_count"]


def test_fr31_follow_unfollow(api, db, new_user):
    a, b = new_user("f31_a"), new_user("f31_b")
    assert follow(api, a, b)["changed"] is True
    assert dgraph_queries.follows(a["_id"], b["_id"])
    assert counters(db, a["_id"]) == (1, 0) and counters(db, b["_id"]) == (0, 1)
    assert follow(api, a, b)["changed"] is False
    assert counters(db, b["_id"]) == (0, 1)
    rows = cassandra_queries.activity(a["_id"], datetime.now(timezone.utc).date())
    assert [(r["activity_type"], r["entity_id"]) for r in rows if r["activity_type"] == "FOLLOW"] == [("FOLLOW", b["_id"])]
    assert ok(api.delete(f"/users/{a['_id']}/follow/{b['_id']}"))["changed"] is True
    assert not dgraph_queries.follows(a["_id"], b["_id"])
    assert counters(db, a["_id"]) == (0, 0) and counters(db, b["_id"]) == (0, 0)
    rows = cassandra_queries.activity(a["_id"], datetime.now(timezone.utc).date())
    assert rows[0]["activity_type"] == "UNFOLLOW"
    assert api.post(f"/users/{a['_id']}/follow/{a['_id']}").status_code == 400


def test_fr32_network_counts(api, db):
    user = db.users.find_one({"username": "alex_lnd"})
    data = ok(api.get(f"/users/{user['_id']}/network"))
    assert data["following_count"] == len(data["following"]) > 0
    assert data["followers_count"] == len(data["followers"])
    assert (data["following_count"], data["followers_count"]) == counters(db, user["_id"])
    assert all(f["username"] for f in data["following"] + data["followers"])


def test_fr33_suggestions(api, db, new_user):
    other = db.teams.find_one({"_id": {"$ne": "904"}}, sort=[("_id", 1)])["_id"]
    a, b, c, d = (new_user(f"f33_{x}") for x in "abcd")
    for user, teams in ((a, ["904", other]), (c, ["904", other]), (d, [])):
        if teams:
            ok(api.put(f"/users/{user['_id']}/preferences", {"favorite_teams": teams}))
    follow(api, a, b)
    follow(api, b, c)
    follow(api, b, d)
    suggestions = ok(api.get(f"/users/{a['_id']}/suggestions"))
    ids = [s["user_id"] for s in suggestions]
    assert ids == [c["_id"], d["_id"]]
    assert suggestions[0]["shared_teams"] == 2 and suggestions[1]["shared_teams"] == 0
    assert a["_id"] not in ids and b["_id"] not in ids


def test_fr34_feed(api, db, new_user):
    authors = [u for u in seeded_users_by(db, {}) if db.users.find_one({"_id": u["_id"]})["status"] == "active"][:3]
    reader = new_user("f34_reader")
    for author in authors:
        follow(api, reader, author)
    feed = ok(api.get(f"/users/{reader['_id']}/feed", limit=20))
    assert len(feed) == 20
    allowed = {a["_id"] for a in authors}
    assert all(item["author"][0]["user_id"] in allowed for item in feed)
    stamps = [ts(item["placed_at"]) for item in feed]
    assert stamps == sorted(stamps, reverse=True)
    newest = list(db.betslips.find({"user_id": {"$in": list(allowed)}}).sort("placed_at", -1).limit(20))
    assert stamps == [ts(s["placed_at"]) for s in newest]
    slips = {s["_id"]: s for s in db.betslips.find({"_id": {"$in": [i["slip_id"] for i in feed]}})}
    for item in feed:
        assert abs(item["stake"] - float(slips[item["slip_id"]]["stake"].to_decimal())) < 1e-9
        assert len(item["selections"]) == len(slips[item["slip_id"]]["selections"])


def test_fr35_network_picks(api, plan, new_user):
    match = plan["betting"][2]["_id"]
    a, b, c, d, e = (new_user(f"f35_{x}") for x in "abcde")
    follow(api, a, b)
    follow(api, b, c)
    follow(api, e, a)
    for user, pick in ((a, "DRAW"), (b, "HOME"), (c, "HOME"), (d, "AWAY"), (e, "AWAY")):
        ok(place(api, user["_id"], [{"match_id": match, "market": "1X2", "selection": pick}], stake=10), 201)
    ok(place(api, c["_id"], [{"match_id": match, "market": "OU_2_5", "selection": "OVER"}], stake=10), 201)
    result = ok(api.get(f"/users/{a['_id']}/network/picks", match_id=match, market="1X2"))
    assert result["counts"] == {"HOME": 2}
    names = {p["slip"][0]["author"][0]["username"] for p in result["pickers"]}
    assert names == {b["username"], c["username"]}
    over = ok(api.get(f"/users/{a['_id']}/network/picks", match_id=match, market="OU_2_5"))
    assert over["counts"] == {"OVER": 1}


def test_fr36_network_leaderboard(api, db, new_user):
    settled = {u["_id"]: u for u in seeded_users_by(db, {"status": {"$in": ["won", "lost"]}})}
    active = [uid for uid in settled if db.users.find_one({"_id": uid})["status"] == "active"]
    chosen = active[:4] + [uid for uid in active if settled[uid]["n"] < 10][:1]
    reader = new_user("f36_reader")
    for uid in chosen:
        ok(api.post(f"/users/{reader['_id']}/follow/{uid}"))
    expected = {}
    for uid in chosen:
        won = db.betslips.count_documents({"user_id": uid, "status": "won"})
        total = db.betslips.count_documents({"user_id": uid, "status": {"$in": ["won", "lost"]}})
        if total >= 10:
            expected[uid] = (won, total)
    board = ok(api.get(f"/users/{reader['_id']}/network/leaderboard"))
    assert {r["user_id"] for r in board} == set(expected)
    for row in board:
        won, total = expected[row["user_id"]]
        assert (row["won"], row["settled"]) == (won, total)
        assert abs(row["accuracy"] - won / total) < 1e-9
    accuracies = [r["accuracy"] for r in board]
    assert accuracies == sorted(accuracies, reverse=True)


def test_fr37_likes_comments(api, plan, new_user):
    author, fan = new_user("f37_author"), new_user("f37_fan")
    slip = ok(place(api, author["_id"], [{"match_id": plan["betting"][0]["_id"], "market": "OU_2_5",
                                          "selection": "UNDER"}], stake=10), 201)
    for _ in range(2):
        liked = ok(api.post(f"/predictions/{slip['_id']}/likes", {"user_id": fan["_id"]}), 201)
    assert liked["like_count"] == 1
    ok(api.post(f"/predictions/{slip['_id']}/comments", {"user_id": fan["_id"], "text": "First comment, nice pick"}), 201)
    time.sleep(1.1)
    ok(api.post(f"/predictions/{slip['_id']}/comments", {"user_id": author["_id"], "text": "Second comment, thanks"}), 201)
    social = ok(api.get(f"/predictions/{slip['_id']}/social"))
    assert social["like_count"] == 1
    assert [c["text"] for c in social["comments"]] == ["First comment, nice pick", "Second comment, thanks"]
    assert [c["author"]["username"] for c in social["comments"]] == [fan["username"], author["username"]]
    long_text = api.post(f"/predictions/{slip['_id']}/comments", {"user_id": fan["_id"], "text": "x" * 281})
    assert long_text.status_code == 400


def test_fr38_shortest_path(api, new_user):
    a, b, c = (new_user(f"f38_{x}") for x in "abc")
    follow(api, a, b)
    follow(api, b, c)
    path = ok(api.get(f"/users/{a['_id']}/path/{c['_id']}"))
    assert [p["user_id"] for p in path["path"]] == [a["_id"], b["_id"], c["_id"]]
    assert path["hops"] == 2
    assert ok(api.get(f"/users/{c['_id']}/path/{a['_id']}"))["path"] == []
