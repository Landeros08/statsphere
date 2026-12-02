from datetime import date, datetime, timezone

from bson.decimal128 import Decimal128
from pymongo.errors import DuplicateKeyError, WriteError

from statsphere import ids
from statsphere.queries import cassandra_queries, dgraph_queries, mongo_queries
from statsphere.services.errors import BadRequest, Conflict, NotFound
from statsphere.sync import outbox

PROFILE_FIELDS = ("display_name", "bio", "avatar_url")
PREFERENCE_FIELDS = ("odds_format", "language", "notifications")


@outbox.handler("dgraph_upsert_user")
def _dgraph_upsert_user(user_id: str, payload: dict) -> None:
    dgraph_queries.upsert_user(user_id, payload["username"], payload["country"], payload.get("is_active", True))


@outbox.handler("dgraph_set_active")
def _dgraph_set_active(user_id: str, payload: dict) -> None:
    dgraph_queries.set_active(user_id, payload["is_active"])


@outbox.handler("dgraph_set_favorites")
def _dgraph_set_favorites(user_id: str, payload: dict) -> None:
    dgraph_queries.set_favorite_teams(user_id, payload["team_ids"])


@outbox.handler("cassandra_log_activity")
def _cassandra_log_activity(user_id: str, payload: dict) -> None:
    cassandra_queries.log_activity(user_id, payload["activity_type"], payload["entity_type"], payload["entity_id"],
                                   payload.get("device", "cli"), payload.get("details"), payload.get("at"))


def log(user_id: str, activity_type: str, entity_type: str, entity_id: str, device: str = "cli",
        details: dict = None) -> None:
    outbox.run_or_enqueue("cassandra", "cassandra_log_activity", user_id, {
        "activity_type": activity_type, "entity_type": entity_type, "entity_id": entity_id, "device": device,
        "details": {k: str(v) for k, v in (details or {}).items()}, "at": datetime.now(timezone.utc)})


def _write_error(error: WriteError) -> BadRequest:
    return BadRequest(f"The data does not pass the MongoDB validator: {error.details.get('errmsg', str(error))}")


def require_user(user_id: str, active: bool = False) -> dict:
    user = mongo_queries.user_by_id(user_id)
    if user is None:
        raise NotFound(f"User {user_id} does not exist")
    if active and user["status"] != "active":
        raise BadRequest(f"User {user_id} is not active")
    return user


def public_user(user: dict) -> dict:
    return {k: v for k, v in user.items() if k != "email"}


def register(data: dict) -> dict:
    username = (data.get("username") or "").strip().lower()
    email = (data.get("email") or "").strip().lower()
    if not username or not email:
        raise BadRequest("username and email are required")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    user = {
        "_id": ids.new_user_id(),
        "username": username,
        "email": email,
        "display_name": (data.get("display_name") or username)[:50],
        "country": (data.get("country") or "").upper(),
        "status": "active",
        "created_at": now,
        "balance": Decimal128("1000.00"),
        "preferences": {"odds_format": "decimal", "language": "en", "favorite_teams": [],
                        "favorite_competitions": [], "notifications": {"match_start": True, "slip_settled": True,
                                                                         "new_follower": True}},
        "stats": {"slips_placed": 0, "slips_won": 0, "slips_lost": 0, "total_staked": Decimal128("0.00"),
                  "total_returned": Decimal128("0.00"), "followers_count": 0, "following_count": 0},
        "active_slips": [],
    }
    try:
        mongo_queries.db().users.insert_one(user)
    except DuplicateKeyError as error:
        field = "username" if "username" in str(error) else "email"
        raise Conflict(f"That {field} is already registered")
    except WriteError as error:
        raise _write_error(error)
    outbox.run_or_enqueue("dgraph", "dgraph_upsert_user", user["_id"],
                          {"username": username, "country": user["country"], "is_active": True})
    log(user["_id"], "REGISTER", "user", user["_id"], data.get("device", "cli"), {"username": username})
    return user


def login(data: dict) -> dict:
    user = mongo_queries.user_by_username((data.get("username") or "").strip().lower())
    if user is None:
        raise NotFound("Unknown username")
    if user["status"] != "active":
        raise BadRequest("This account is deactivated")
    log(user["_id"], "LOGIN", "session", user["_id"], data.get("device", "cli"))
    return public_user(user)


def find_by_username(username: str) -> dict:
    user = mongo_queries.user_by_username((username or "").strip().lower())
    if user is None:
        raise NotFound(f"User {username} does not exist")
    return public_user(user)


def get_profile(user_id: str) -> dict:
    return public_user(require_user(user_id))


def update_profile(user_id: str, data: dict) -> dict:
    require_user(user_id)
    changes = {k: data[k] for k in PROFILE_FIELDS if k in data}
    if not changes:
        raise BadRequest(f"Send at least one of {', '.join(PROFILE_FIELDS)}")
    try:
        mongo_queries.db().users.update_one({"_id": user_id}, {"$set": changes})
    except WriteError as error:
        raise _write_error(error)
    return get_profile(user_id)


def set_preferences(user_id: str, data: dict) -> dict:
    require_user(user_id)
    changes = {f"preferences.{k}": data[k] for k in PREFERENCE_FIELDS if k in data}
    team_ids = None
    if "favorite_teams" in data:
        team_ids = [str(t) for t in data["favorite_teams"]]
        teams = {t["_id"]: t for t in mongo_queries.db().teams.find({"_id": {"$in": team_ids}}, {"name": 1})}
        missing = [t for t in team_ids if t not in teams]
        if missing:
            raise BadRequest(f"Unknown team ids: {', '.join(missing)}")
        changes["preferences.favorite_teams"] = [{"team_id": t, "name": teams[t]["name"]} for t in team_ids]
    if "favorite_competitions" in data:
        changes["preferences.favorite_competitions"] = [str(c) for c in data["favorite_competitions"]]
    if not changes:
        raise BadRequest("Nothing to update")
    try:
        mongo_queries.db().users.update_one({"_id": user_id}, {"$set": changes})
    except WriteError as error:
        raise _write_error(error)
    if team_ids is not None:
        outbox.run_or_enqueue("dgraph", "dgraph_set_favorites", user_id, {"team_ids": team_ids})
    return get_profile(user_id)["preferences"]


def activity(user_id: str, day: str = None) -> list:
    require_user(user_id)
    try:
        target = date.fromisoformat(day) if day else datetime.now(timezone.utc).date()
    except ValueError:
        raise BadRequest("date must be YYYY-MM-DD")
    return cassandra_queries.activity(user_id, target)


def deactivate(user_id: str) -> dict:
    require_user(user_id)
    mongo_queries.db().users.update_one({"_id": user_id}, {"$set": {"status": "inactive"}})
    outbox.run_or_enqueue("dgraph", "dgraph_set_active", user_id, {"is_active": False})
    log(user_id, "DEACTIVATE", "user", user_id)
    return {"user_id": user_id, "status": "inactive"}
