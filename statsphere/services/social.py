from datetime import datetime, timezone

from statsphere import ids
from statsphere.queries import dgraph_queries, mongo_queries
from statsphere.services import accounts
from statsphere.services.errors import BadRequest, NotFound
from statsphere.sync import outbox


@outbox.handler("mongo_follow_counters")
def _mongo_follow_counters(user_id: str, payload: dict) -> None:
    delta = int(payload["delta"])
    mongo_queries.db().users.update_one({"_id": user_id}, {"$inc": {"stats.following_count": delta}})
    mongo_queries.db().users.update_one({"_id": payload["target"]}, {"$inc": {"stats.followers_count": delta}})


def _two_users(user_id: str, target_id: str) -> tuple:
    if user_id == target_id:
        raise BadRequest("A user cannot follow themselves")
    return accounts.require_user(user_id, active=True), accounts.require_user(target_id)


def follow(user_id: str, target_id: str) -> dict:
    _two_users(user_id, target_id)
    if dgraph_queries.follows(user_id, target_id):
        return {"user_id": user_id, "following": target_id, "changed": False}
    dgraph_queries.set_follow(user_id, target_id, True)
    outbox.run_or_enqueue("mongodb", "mongo_follow_counters", user_id, {"target": target_id, "delta": 1})
    accounts.log(user_id, "FOLLOW", "user", target_id)
    return {"user_id": user_id, "following": target_id, "changed": True}


def unfollow(user_id: str, target_id: str) -> dict:
    _two_users(user_id, target_id)
    if not dgraph_queries.follows(user_id, target_id):
        return {"user_id": user_id, "unfollowed": target_id, "changed": False}
    dgraph_queries.set_follow(user_id, target_id, False)
    outbox.run_or_enqueue("mongodb", "mongo_follow_counters", user_id, {"target": target_id, "delta": -1})
    accounts.log(user_id, "UNFOLLOW", "user", target_id)
    return {"user_id": user_id, "unfollowed": target_id, "changed": True}


def network(user_id: str) -> dict:
    accounts.require_user(user_id)
    data = dgraph_queries.network(user_id)
    if data is None:
        raise NotFound(f"User {user_id} is not in the graph")
    data.setdefault("following", [])
    data.setdefault("followers", [])
    return data


def suggestions(user_id: str) -> list:
    accounts.require_user(user_id)
    return dgraph_queries.suggestions(user_id)


def feed(user_id: str, limit: int = 20) -> list:
    accounts.require_user(user_id)
    items = dgraph_queries.feed(user_id, max(1, min(int(limit), 50)))
    slips = mongo_queries.slips_by_ids([i["slip_id"] for i in items])
    for item in items:
        slip = slips.get(item["slip_id"])
        if slip:
            item["stake"] = slip["stake"]
            item["total_odds"] = slip["total_odds"]
            item["selections"] = [{k: leg[k] for k in ("match_id", "home_team", "away_team", "market", "selection",
                                                       "odds", "result")} for leg in slip["selections"]]
            item.pop("has_pick", None)
    return items


def network_picks(user_id: str, match_id: str, market: str = "1X2") -> dict:
    accounts.require_user(user_id)
    if mongo_queries.match_by_id(match_id) is None:
        raise NotFound(f"Match {match_id} does not exist")
    return {"match_id": match_id, "market": market, **dgraph_queries.network_picks(user_id, match_id, market)}


def network_leaderboard(user_id: str) -> list:
    accounts.require_user(user_id)
    return dgraph_queries.network_leaderboard(user_id)


def _require_slip(slip_id: str) -> dict:
    slip = mongo_queries.db().betslips.find_one({"_id": slip_id}, {"user_id": 1})
    if slip is None:
        raise NotFound(f"Prediction {slip_id} does not exist")
    return slip


def like(slip_id: str, user_id: str) -> dict:
    _require_slip(slip_id)
    accounts.require_user(user_id, active=True)
    dgraph_queries.like(user_id, slip_id)
    accounts.log(user_id, "LIKE", "betslip", slip_id)
    return prediction_social(slip_id)


def comment(slip_id: str, user_id: str, text: str) -> dict:
    _require_slip(slip_id)
    accounts.require_user(user_id, active=True)
    text = (text or "").strip()
    if not 1 <= len(text) <= 280:
        raise BadRequest("Comments need between 1 and 280 characters")
    comment_id = ids.new_comment_id()
    dgraph_queries.add_comment(comment_id, user_id, slip_id, text, datetime.now(timezone.utc).replace(microsecond=0))
    accounts.log(user_id, "COMMENT", "betslip", slip_id)
    return {"comment_id": comment_id, "slip_id": slip_id, "text": text}


def prediction_social(slip_id: str) -> dict:
    _require_slip(slip_id)
    data = dgraph_queries.prediction_social(slip_id) or {"slip_id": slip_id, "like_count": 0}
    data.setdefault("comments", [])
    return data


def path(user_id: str, target_id: str) -> dict:
    accounts.require_user(user_id)
    accounts.require_user(target_id)
    chain = dgraph_queries.shortest_path(user_id, target_id)
    return {"from": user_id, "to": target_id, "hops": max(len(chain) - 1, 0), "path": chain}
