from datetime import timedelta

from cassandra.concurrent import execute_concurrent_with_args
from cassandra.util import uuid_from_time

from statsphere import ids
from statsphere.connections import cassandra_conn
from statsphere.loading import dgraph_bulk

COMMENTS = [
    "Great pick, I am on the same side.",
    "Bold call, I do not see it happening.",
    "{team} look strong at the moment, good choice.",
    "No way, {team} always struggle in this kind of match.",
    "The xG numbers back this one.",
    "Same pick here, let us hope it lands.",
    "Too many legs for me, but good luck.",
    "I would have gone with the under.",
    "This one is free money.",
    "Respect for backing {team}.",
]


def generate_follows(rng, users: list, now) -> list:
    popularity = {u["_id"]: rng.paretovariate(1.6) for u in users}
    by_id = {u["_id"]: u for u in users}
    follows = set()
    for user in users:
        wanted = max(2, min(60, int(rng.paretovariate(1.5) * 5)))
        candidates = [u for u in users if u["_id"] != user["_id"]]
        weights = [popularity[c["_id"]] * (2.5 if set(c["favorite_teams"]) & set(user["favorite_teams"]) else 1.0)
                   for c in candidates]
        chosen = set()
        for target in rng.choices(candidates, weights=weights, k=wanted * 2):
            if len(chosen) >= wanted:
                break
            chosen.add(target["_id"])
        follows.update((user["_id"], t) for t in chosen)
    alex, santi = users[0]["_id"], users[1]["_id"]
    follows.add((alex, santi))
    follows.add((santi, alex))
    out = []
    for follower, followed in sorted(follows):
        start = max(by_id[follower]["created_at"], by_id[followed]["created_at"])
        at = start + (now - start) * rng.random()
        out.append({"follower": follower, "followed": followed, "at": at})
        by_id[follower]["stats"]["following_count"] += 1
        by_id[followed]["stats"]["followers_count"] += 1
    return out


def generate_reactions(rng, users: list, follows: list, slips: list, catalog: dict, now) -> tuple:
    followers = {}
    for f in follows:
        followers.setdefault(f["followed"], []).append(f["follower"])
    active = {u["_id"] for u in users if u["status"] == "active"}
    likes, comments = [], []
    for slip in slips:
        fans = [f for f in followers.get(slip["user_id"], []) if f in active]
        for fan in fans:
            if rng.random() < 0.12:
                likes.append({"user_id": fan, "slip_id": slip["_id"],
                              "at": min(now, slip["placed_at"] + timedelta(minutes=rng.randint(5, 720)))})
        if fans and rng.random() < 0.1:
            for n in range(rng.randint(1, 2)):
                leg = rng.choice(slip["selections"])
                team = leg["home_team"] if leg["selection"] in ("HOME", "YES", "OVER") else leg["away_team"]
                comments.append({
                    "_id": ids.comment_id(slip["_id"], n),
                    "user_id": rng.choice(fans),
                    "slip_id": slip["_id"],
                    "text": rng.choice(COMMENTS).format(team=team),
                    "created_at": min(now, slip["placed_at"] + timedelta(minutes=rng.randint(5, 360) + n * 30)),
                })
    return likes, comments


def generate_activity(rng, users: list, follows: list, slips: list, comments: list, catalog: dict, now) -> list:
    matches = [m["_id"] for m in catalog["matches"]]
    rows = []

    def add(user_id, at, kind, entity_type, entity_id, extra=None):
        rows.append((user_id, at.date(), at, uuid_from_time(at), kind, entity_type, entity_id, "cli", extra or {}))

    for user in users:
        add(user["_id"], user["created_at"], "REGISTER", "user", user["_id"], {"username": user["username"]})
        day = user["created_at"]
        while day < now:
            if rng.random() < (0.45 if user["status"] == "active" else 0.1):
                at = min(now, day + timedelta(minutes=rng.randint(0, 600)))
                add(user["_id"], at, "LOGIN", "session", user["_id"])
                for k in range(rng.randint(0, 3)):
                    add(user["_id"], min(now, at + timedelta(minutes=2 + 3 * k)), "VIEW_MATCH", "match",
                        rng.choice(matches))
            day += timedelta(days=1)
    for s in slips:
        add(s["user_id"], s["placed_at"], "PLACE_PREDICTION", "betslip", s["_id"],
            {"legs": str(len(s["selections"])), "stake": str(s["stake"])})
    for f in follows:
        add(f["follower"], f["at"], "FOLLOW", "user", f["followed"])
    for c in comments:
        add(c["user_id"], c["created_at"], "COMMENT", "betslip", c["slip_id"])
    return rows


def write_follows(follows: list, user_uids: dict) -> int:
    return dgraph_bulk.add_edges([(user_uids[f["follower"]], "follows", user_uids[f["followed"]]) for f in follows])


def write_reactions(likes: list, comments: list, user_uids: dict, prediction_uids: dict) -> dict:
    dgraph_bulk.add_edges([(user_uids[l["user_id"]], "likes", prediction_uids[l["slip_id"]]) for l in likes])
    nodes = [(c["_id"], "Comment", {"comment_id": c["_id"], "text": c["text"], "created_at": c["created_at"]})
             for c in comments]
    uids = dgraph_bulk.create_nodes(nodes)
    edges = []
    for c in comments:
        edges.append((uids[c["_id"]], "author", user_uids[c["user_id"]]))
        edges.append((uids[c["_id"]], "on_prediction", prediction_uids[c["slip_id"]]))
    dgraph_bulk.add_edges(edges)
    return {"likes": len(likes), "comments": len(comments)}


def write_activity(rows: list) -> int:
    session = cassandra_conn.get_session()
    statement = session.prepare(
        "INSERT INTO user_activity_by_day (user_id, activity_date, activity_ts, activity_id, activity_type, "
        "entity_type, entity_id, device, details) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)")
    execute_concurrent_with_args(session, statement, rows, concurrency=64, raise_on_first_error=True)
    return len(rows)
