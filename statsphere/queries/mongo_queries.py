import re
from datetime import datetime, timedelta, timezone

from bson.decimal128 import Decimal128

from statsphere.connections import mongo_conn

PAGE_SIZE = 20


def db():
    return mongo_conn.get_db()


def user_by_id(user_id: str):
    return db().users.find_one({"_id": user_id})


def user_by_username(username: str):
    return db().users.find_one({"username": username})


def competitions() -> list:
    return list(db().competitions.find().sort("_id", 1))


def matches_by_competition(competition_id: str, season_id: str, status: str = None) -> list:
    query = {"competition.competition_id": competition_id, "competition.season_id": season_id}
    if status:
        query["status"] = status
    projection = {"lineups": 0, "goal_rates": 0}
    return list(db().matches.find(query, projection).sort("kickoff", 1))


def match_by_id(match_id: str):
    return db().matches.find_one({"_id": match_id}, {"goal_rates": 0})


def team_by_id(team_id: str):
    return db().teams.find_one({"_id": team_id})


def player_by_id(player_id: str):
    return db().players.find_one({"_id": player_id})


def search_names(prefix: str, limit: int = 10) -> dict:
    pattern = {"$regex": "^" + re.escape(prefix.strip().lower())}
    return {
        "teams": list(db().teams.find({"name_lower": pattern}, {"name": 1, "country": 1}).limit(limit)),
        "players": list(db().players.find({"name_lower": pattern}, {"name": 1, "team_name": 1, "position": 1}).limit(limit)),
    }


def debit_and_track_slip(user_id: str, stake: Decimal128, summary: dict):
    return db().users.find_one_and_update(
        {"_id": user_id, "status": "active", "balance": {"$gte": stake}},
        {"$inc": {"balance": Decimal128(f"-{stake.to_decimal()}"), "stats.slips_placed": 1, "stats.total_staked": stake},
         "$push": {"active_slips": {"$each": [summary], "$slice": -20}}},
        projection={"balance": 1})


def refund_slip(user_id: str, slip_id: str, stake: Decimal128) -> None:
    db().users.update_one({"_id": user_id},
                          {"$inc": {"balance": stake, "stats.slips_placed": -1,
                                    "stats.total_staked": Decimal128(f"-{stake.to_decimal()}")},
                           "$pull": {"active_slips": {"slip_id": slip_id}}})


def slip_history(user_id: str, status: str = None, date_from: datetime = None, date_to: datetime = None,
                 page: int = 1) -> list:
    cursor = db().betslips.find(slip_history_filter(user_id, status, date_from, date_to)).sort("placed_at", -1)
    return list(cursor.skip((max(page, 1) - 1) * PAGE_SIZE).limit(PAGE_SIZE))


def slip_history_filter(user_id: str, status: str = None, date_from: datetime = None, date_to: datetime = None) -> dict:
    query = {"user_id": user_id}
    if status:
        query["status"] = status
    if date_from or date_to:
        query["placed_at"] = {}
        if date_from:
            query["placed_at"]["$gte"] = date_from
        if date_to:
            query["placed_at"]["$lt"] = date_to
    return query


def slips_by_ids(slip_ids: list) -> dict:
    return {s["_id"]: s for s in db().betslips.find({"_id": {"$in": slip_ids}})}


def dashboard(user_id: str) -> dict:
    result = list(db().betslips.aggregate([
        {"$match": {"user_id": user_id, "status": {"$in": ["won", "lost"]}}},
        {"$facet": {
            "overall": [
                {"$group": {"_id": None, "slips": {"$sum": 1},
                            "won": {"$sum": {"$cond": [{"$eq": ["$status", "won"]}, 1, 0]}},
                            "staked": {"$sum": "$stake"}, "returned": {"$sum": "$payout"}}},
                {"$project": {"_id": 0, "slips": 1, "won": 1, "staked": 1, "returned": 1,
                              "win_rate": {"$divide": ["$won", "$slips"]},
                              "profit": {"$subtract": ["$returned", "$staked"]},
                              "roi": {"$divide": [{"$subtract": ["$returned", "$staked"]}, "$staked"]}}}],
            "by_market": [
                {"$unwind": "$selections"},
                {"$group": {"_id": "$selections.market", "picks": {"$sum": 1},
                            "hits": {"$sum": {"$cond": [{"$eq": ["$selections.result", "won"]}, 1, 0]}}}},
                {"$project": {"_id": 0, "market": "$_id", "picks": 1, "hits": 1,
                              "hit_rate": {"$divide": ["$hits", "$picks"]}}},
                {"$sort": {"picks": -1}}],
        }}]))
    return result[0] if result else {"overall": [], "by_market": []}


def leaderboard(days: int = 30, min_slips: int = 10, limit: int = 20) -> list:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    return list(db().betslips.aggregate([
        {"$match": {"status": {"$in": ["won", "lost"]}, "settled_at": {"$gte": since}}},
        {"$group": {"_id": "$user_id", "username": {"$first": "$username"}, "slips": {"$sum": 1},
                    "staked": {"$sum": "$stake"}, "returned": {"$sum": "$payout"}}},
        {"$match": {"slips": {"$gte": min_slips}}},
        {"$addFields": {"roi": {"$divide": [{"$subtract": ["$returned", "$staked"]}, "$staked"]}}},
        {"$sort": {"roi": -1}},
        {"$limit": limit * 2},
        {"$lookup": {"from": "users", "localField": "_id", "foreignField": "_id", "as": "u",
                     "pipeline": [{"$project": {"status": 1, "country": 1}}]}},
        {"$unwind": "$u"},
        {"$match": {"u.status": "active"}},
        {"$limit": limit},
        {"$project": {"_id": 0, "user_id": "$_id", "username": 1, "country": "$u.country", "slips": 1, "roi": 1}},
    ]))


def team_form(team_id: str, limit: int = 5) -> list:
    return list(db().matches.aggregate(team_form_pipeline(team_id, limit)))


def team_form_pipeline(team_id: str, limit: int = 5) -> list:
    return [
        {"$match": {"team_ids": team_id, "status": "finished"}},
        {"$sort": {"kickoff": -1}},
        {"$limit": limit},
        {"$project": {"kickoff": 1, "home": {"$eq": ["$home_team.team_id", team_id]},
                      "hs": "$final_stats.home_score", "aws": "$final_stats.away_score",
                      "opponent": {"$cond": [{"$eq": ["$home_team.team_id", team_id]},
                                             "$away_team.name", "$home_team.name"]}}},
        {"$project": {"kickoff": 1, "opponent": 1,
                      "goals_for": {"$cond": ["$home", "$hs", "$aws"]},
                      "goals_against": {"$cond": ["$home", "$aws", "$hs"]}}},
        {"$addFields": {"result": {"$switch": {"branches": [
            {"case": {"$gt": ["$goals_for", "$goals_against"]}, "then": "W"},
            {"case": {"$lt": ["$goals_for", "$goals_against"]}, "then": "L"}], "default": "D"}}}},
    ]


def exposure(match_id: str) -> list:
    return list(db().betslips.aggregate(exposure_pipeline(match_id)))


def exposure_pipeline(match_id: str) -> list:
    return [
        {"$match": {"status": "pending", "selections.match_id": match_id}},
        {"$unwind": "$selections"},
        {"$match": {"selections.match_id": match_id}},
        {"$group": {"_id": {"market": "$selections.market", "selection": "$selections.selection"},
                    "slips": {"$sum": 1}, "total_stake": {"$sum": "$stake"},
                    "max_liability": {"$sum": "$potential_return"}}},
        {"$sort": {"total_stake": -1}},
        {"$project": {"_id": 0, "market": "$_id.market", "selection": "$_id.selection", "slips": 1,
                      "total_stake": 1, "max_liability": 1}},
    ]
