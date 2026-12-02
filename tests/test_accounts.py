from datetime import datetime, timezone

from statsphere.queries import cassandra_queries, dgraph_queries
from tests.helpers import ok, ts


def today_rows(user_id: str) -> list:
    return cassandra_queries.activity(user_id, datetime.now(timezone.utc).date())


def node(dq, user_id: str) -> list:
    return dq("query q($u: string) { q(func: eq(user_id, $u)) { uid username is_active teams: count(favorite_team) } }",
              {"$u": user_id})["q"]


def test_fr01_register_user(api, db, dq, unique):
    username = unique("register")
    user = ok(api.post("/users", {"username": username, "email": f"{username}@mail.com", "country": "MX"}), 201)
    doc = db.users.find_one({"_id": user["_id"]})
    assert float(doc["balance"].to_decimal()) == 1000.0
    assert doc["status"] == "active" and doc["country"] == "MX"
    nodes = node(dq, user["_id"])
    assert len(nodes) == 1 and nodes[0]["username"] == username
    assert [r["activity_type"] for r in today_rows(user["_id"])].count("REGISTER") == 1
    again = api.post("/users", {"username": unique("register2"), "email": f"{username}@mail.com", "country": "MX"})
    assert again.status_code == 409
    assert db.users.count_documents({"email": f"{username}@mail.com"}) == 1


def test_fr02_login_session(api, new_user):
    user = new_user("login")
    session = ok(api.post("/sessions", {"username": user["username"], "device": "cli"}))
    assert session["_id"] == user["_id"] and "email" not in session
    logins = [r for r in today_rows(user["_id"]) if r["activity_type"] == "LOGIN"]
    assert len(logins) == 1 and logins[0]["device"] == "cli"
    assert api.post("/sessions", {"username": "nobody_here_x"}).status_code == 404


def test_fr03_edit_profile(api, new_user):
    user = new_user("profile")
    bio = ("Leverkusen fan who checks the xG after every match. " * 2)[:50]
    assert len(bio) == 50
    ok(api.patch(f"/users/{user['_id']}", {"bio": bio, "display_name": "Test Profile"}))
    profile = ok(api.get(f"/users/{user['_id']}"))
    assert profile["bio"] == bio and profile["display_name"] == "Test Profile"
    assert api.patch(f"/users/{user['_id']}", {"bio": "x" * 300}).status_code == 400
    assert ok(api.get(f"/users/{user['_id']}"))["bio"] == bio


def test_fr04_preferences(api, db, dq, new_user):
    user = new_user("prefs")
    other = db.teams.find_one({"_id": {"$ne": "904"}}, sort=[("_id", 1)])
    prefs = ok(api.put(f"/users/{user['_id']}/preferences",
                       {"favorite_teams": ["904", other["_id"]], "odds_format": "american", "language": "es"}))
    assert [t["team_id"] for t in prefs["favorite_teams"]] == ["904", other["_id"]]
    doc = db.users.find_one({"_id": user["_id"]})
    assert doc["preferences"]["odds_format"] == "american" and doc["preferences"]["language"] == "es"
    assert node(dq, user["_id"])[0]["teams"] == 2
    assert api.put(f"/users/{user['_id']}/preferences", {"odds_format": "fractional"}).status_code == 400
    assert db.users.find_one({"_id": user["_id"]})["preferences"]["odds_format"] == "american"


def test_fr05_daily_activity(api, new_user, finished_match):
    user = new_user("activity")
    other = new_user("activity2")
    ok(api.post("/sessions", {"username": user["username"], "device": "cli"}))
    ok(api.get(f"/matches/{finished_match['_id']}", user_id=user["_id"]))
    ok(api.post(f"/users/{user['_id']}/follow/{other['_id']}"))
    rows = ok(api.get(f"/users/{user['_id']}/activity", date=datetime.now(timezone.utc).date().isoformat()))
    assert [r["activity_type"] for r in rows] == ["FOLLOW", "VIEW_MATCH", "LOGIN", "REGISTER"]
    stamps = [ts(r["activity_ts"]) for r in rows]
    assert stamps == sorted(stamps, reverse=True)
    assert rows[1]["entity_id"] == finished_match["_id"]


def test_fr06_deactivate(api, db, dq, new_user):
    board = ok(api.get("/leaderboard"))
    assert board, "the leaderboard is empty, reload the data"
    target = board[0]["user_id"]
    a, b = new_user("deact_a"), new_user("deact_b")
    ok(api.post(f"/users/{b['_id']}/follow/{target}"))
    ok(api.post(f"/users/{a['_id']}/follow/{b['_id']}"))
    assert target in [s["user_id"] for s in ok(api.get(f"/users/{a['_id']}/suggestions"))]
    try:
        assert ok(api.delete(f"/users/{target}"))["status"] == "inactive"
        assert db.users.find_one({"_id": target})["status"] == "inactive"
        assert node(dq, target)[0]["is_active"] is False
        assert target not in [u["user_id"] for u in ok(api.get("/leaderboard"))]
        assert target not in [s["user_id"] for s in ok(api.get(f"/users/{a['_id']}/suggestions"))]
        assert api.post("/sessions", {"username": board[0]["username"]}).status_code == 400
    finally:
        db.users.update_one({"_id": target}, {"$set": {"status": "active"}})
        dgraph_queries.set_active(target, True)
        api.delete(f"/users/{b['_id']}/follow/{target}")
