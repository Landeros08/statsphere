from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from bson.decimal128 import Decimal128
from pymongo.errors import PyMongoError

from statsphere import ids
from statsphere.queries import cassandra_queries, dgraph_queries, mongo_queries
from statsphere.services import accounts
from statsphere.services.errors import BadRequest, NotFound
from statsphere.sync import outbox

CENT = Decimal("0.01")
MAX_LEGS = 5


@outbox.handler("cassandra_feed_rows")
def _cassandra_feed_rows(slip_id: str, payload: dict) -> None:
    cassandra_queries.add_feed_rows(slip_id, payload["user_id"], payload["username"], payload["placed_at"],
                                    payload["stake"], payload["legs"])


@outbox.handler("dgraph_add_prediction")
def _dgraph_add_prediction(slip_id: str, payload: dict) -> None:
    dgraph_queries.add_prediction(slip_id, payload["user_id"], payload["placed_at"], payload["legs"])


def _stake(value) -> Decimal:
    try:
        stake = Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError):
        raise BadRequest("stake must be a number")
    if stake <= 0:
        raise BadRequest("stake must be greater than zero")
    return stake


def place_slip(data: dict) -> dict:
    user = accounts.require_user(data.get("user_id", ""), active=True)
    stake = _stake(data.get("stake"))
    requested = data.get("selections") or []
    if not 1 <= len(requested) <= MAX_LEGS:
        raise BadRequest(f"A slip needs between 1 and {MAX_LEGS} selections")
    match_ids = [str(s.get("match_id")) for s in requested]
    if len(set(match_ids)) != len(match_ids):
        raise BadRequest("Each selection must be on a different match")
    matches = {m["_id"]: m for m in mongo_queries.db().matches.find({"_id": {"$in": match_ids}})}
    legs, total = [], Decimal("1")
    for s in requested:
        match = matches.get(str(s.get("match_id")))
        if match is None:
            raise NotFound(f"Match {s.get('match_id')} does not exist")
        if match["status"] != "scheduled":
            raise BadRequest(f"Match {match['_id']} already started, predictions are closed")
        market = next((m for m in match["markets"] if m["k"] == s.get("market")), None)
        if market is None:
            raise BadRequest(f"Unknown market {s.get('market')}")
        price = next((x["odds"] for x in market["selections"] if x["sel"] == s.get("selection")), None)
        if price is None:
            raise BadRequest(f"Unknown selection {s.get('selection')} for market {market['k']}")
        legs.append({"match_id": match["_id"], "home_team": match["home_team"]["name"],
                     "away_team": match["away_team"]["name"], "kickoff": match["kickoff"], "market": market["k"],
                     "selection": s["selection"], "odds": float(price), "result": "pending"})
        total *= Decimal(str(price))
    total_odds = float(total.quantize(CENT, rounding=ROUND_HALF_UP))
    potential = (stake * Decimal(str(total_odds))).quantize(CENT, rounding=ROUND_HALF_UP)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    slip_id = ids.new_slip_id()
    summary = {"slip_id": slip_id, "type": "single" if len(legs) == 1 else "parlay", "legs": len(legs),
               "stake": Decimal128(str(stake)), "total_odds": total_odds, "placed_at": now}
    if mongo_queries.debit_and_track_slip(user["_id"], Decimal128(str(stake)), summary) is None:
        raise BadRequest("Balance is too low for this stake")
    slip = {"_id": slip_id, "user_id": user["_id"], "username": user["username"], "type": summary["type"],
            "stake": Decimal128(str(stake)), "total_odds": total_odds, "potential_return": Decimal128(str(potential)),
            "payout": Decimal128("0.00"), "status": "pending", "placed_at": now, "settled_at": None,
            "selections": legs}
    try:
        mongo_queries.db().betslips.insert_one(slip)
    except PyMongoError as error:
        mongo_queries.refund_slip(user["_id"], slip_id, Decimal128(str(stake)))
        raise BadRequest(f"The slip could not be saved: {error}")
    leg_payload = [{"match_id": l["match_id"], "market": l["market"], "selection": l["selection"], "odds": l["odds"]}
                   for l in legs]
    outbox.run_or_enqueue("cassandra", "cassandra_feed_rows", slip_id, {
        "user_id": user["_id"], "username": user["username"], "placed_at": now, "stake": str(stake), "legs": leg_payload})
    outbox.run_or_enqueue("dgraph", "dgraph_add_prediction", slip_id, {
        "user_id": user["_id"], "placed_at": now, "legs": leg_payload})
    accounts.log(user["_id"], "PLACE_PREDICTION", "betslip", slip_id, data.get("device", "cli"),
                 {"legs": len(legs), "stake": stake})
    return slip


def active_slips(user_id: str) -> list:
    return accounts.require_user(user_id)["active_slips"]


def _parse_day(value: str, name: str):
    if not value:
        return None
    try:
        return datetime.combine(date.fromisoformat(value), datetime.min.time(), tzinfo=timezone.utc)
    except ValueError:
        raise BadRequest(f"{name} must be YYYY-MM-DD")


def history(user_id: str, status: str = None, date_from: str = None, date_to: str = None, page: int = 1) -> dict:
    accounts.require_user(user_id)
    if status and status not in ("pending", "won", "lost"):
        raise BadRequest("status must be pending, won or lost")
    start = _parse_day(date_from, "from")
    end = _parse_day(date_to, "to")
    end = end + timedelta(days=1) if end else None
    rows = mongo_queries.slip_history(user_id, status, start, end, int(page))
    return {"page": int(page), "page_size": mongo_queries.PAGE_SIZE, "slips": rows}


def prediction_feed(match_id: str, limit: int = 20) -> list:
    if mongo_queries.match_by_id(match_id) is None:
        raise NotFound(f"Match {match_id} does not exist")
    return cassandra_queries.prediction_feed(match_id, max(1, min(int(limit), 100)))


def dashboard(user_id: str) -> dict:
    user = accounts.require_user(user_id)
    data = mongo_queries.dashboard(user_id)
    overall = data["overall"][0] if data["overall"] else {"slips": 0, "won": 0, "win_rate": 0, "profit": 0, "roi": 0}
    return {"user_id": user_id, "username": user["username"], "balance": user["balance"], "overall": overall,
            "by_market": data["by_market"], "pending": len(user["active_slips"])}


def leaderboard() -> list:
    return mongo_queries.leaderboard()


def exposure(match_id: str) -> list:
    if mongo_queries.match_by_id(match_id) is None:
        raise NotFound(f"Match {match_id} does not exist")
    return mongo_queries.exposure(match_id)
