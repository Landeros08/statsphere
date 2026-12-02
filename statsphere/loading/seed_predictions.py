import heapq
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from bson.decimal128 import Decimal128
from cassandra.concurrent import execute_concurrent_with_args

from statsphere import ids
from statsphere.connections import cassandra_conn, mongo_conn
from statsphere.loading import dgraph_bulk
from statsphere.replay import settlement

LEG_WEIGHTS = [45, 25, 15, 10, 5]
MARKET_WEIGHTS = {"1X2": 60, "OU_2_5": 25, "BTTS": 15}
STAKES = [5, 10, 10, 20, 20, 25, 50, 50, 100]
CENT = Decimal("0.01")


def _money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def _choose_selection(rng, match: dict, market: str, favorites: list) -> tuple:
    selections = next(m["selections"] for m in match["markets"] if m["k"] == market)
    if market == "1X2" and rng.random() < 0.5:
        if match["home_team"]["team_id"] in favorites:
            return "HOME", next(s["odds"] for s in selections if s["sel"] == "HOME")
        if match["away_team"]["team_id"] in favorites:
            return "AWAY", next(s["odds"] for s in selections if s["sel"] == "AWAY")
    weights = [(1.0 / s["odds"]) ** 0.8 for s in selections]
    chosen = rng.choices(selections, weights=weights)[0]
    return chosen["sel"], chosen["odds"]


def _build_slip(rng, user: dict, legs_matches: list, catalog: dict, placed_at, finished: bool, index: int) -> dict:
    selections = []
    total = 1.0
    for match in legs_matches:
        market = rng.choices(list(MARKET_WEIGHTS), weights=list(MARKET_WEIGHTS.values()))[0]
        sel, odds = _choose_selection(rng, match, market, user["favorite_teams"])
        result = "pending"
        if finished:
            hg, ag = catalog["scores"][match["_id"]]
            result = settlement.leg_result(market, sel, hg, ag)
        selections.append({"match_id": match["_id"], "home_team": match["home_team"]["name"],
                           "away_team": match["away_team"]["name"], "kickoff": match["kickoff"],
                           "market": market, "selection": sel, "odds": float(odds), "result": result})
        total *= odds
    return {
        "_id": ids.slip_id(user["_id"], index),
        "user_id": user["_id"],
        "username": user["username"],
        "type": "single" if len(selections) == 1 else "parlay",
        "total_odds": round(total, 2),
        "status": settlement.slip_status([s["result"] for s in selections]),
        "placed_at": placed_at,
        "settled_at": max(m["kickoff"] for m in legs_matches) + timedelta(minutes=115) if finished else None,
        "selections": selections,
    }


def _candidates(rng, user: dict, finished: list, scheduled: list, catalog: dict, now) -> list:
    out = []
    n_hist = rng.randint(8, 28) if user["status"] == "active" else rng.randint(3, 10)
    for k in range(n_hist):
        i = rng.randrange(len(finished))
        legs = min(rng.choices(range(1, 6), weights=LEG_WEIGHTS)[0], len(finished) - i)
        first = finished[i]["kickoff"]
        placed_at = first - timedelta(minutes=rng.randint(10, 2880))
        if placed_at <= user["created_at"]:
            continue
        out.append(_build_slip(rng, user, finished[i:i + legs], catalog, placed_at, True, k))
    if user["status"] == "active" and scheduled:
        for k in range(rng.randint(0, 4)):
            i = rng.randrange(min(len(scheduled), 6))
            legs = min(rng.choices(range(1, 6), weights=LEG_WEIGHTS)[0], len(scheduled) - i)
            placed_at = now - timedelta(minutes=rng.randint(30, 4320))
            out.append(_build_slip(rng, user, scheduled[i:i + legs], catalog, placed_at, False, 1000 + k))
    return sorted(out, key=lambda s: s["placed_at"])


def generate(rng, users: list, catalog: dict, now) -> list:
    finished = [m for m in catalog["matches"] if m["status"] == "finished"]
    scheduled = [m for m in catalog["matches"] if m["status"] == "scheduled"]
    slips = []
    for user in users:
        balance = Decimal("1000.00")
        payouts = []
        stats = user["stats"]
        for slip in _candidates(rng, user, finished, scheduled, catalog, now):
            while payouts and payouts[0][0] <= slip["placed_at"]:
                balance += heapq.heappop(payouts)[1]
            if balance < 5:
                continue
            stake = min(_money(rng.choice(STAKES)), balance.quantize(CENT))
            potential = _money(stake * Decimal(str(slip["total_odds"])))
            slip["stake"] = stake
            slip["potential_return"] = potential
            slip["payout"] = potential if slip["status"] == "won" else Decimal("0.00")
            balance -= stake
            stats["slips_placed"] += 1
            stats["total_staked"] += stake
            if slip["status"] == "pending":
                user["active_slips"].append(slip)
            else:
                stats["slips_won" if slip["status"] == "won" else "slips_lost"] += 1
                stats["total_returned"] += slip["payout"]
                if slip["payout"] > 0:
                    heapq.heappush(payouts, (slip["settled_at"], slip["payout"], slip["_id"]))
            slips.append(slip)
        while payouts:
            balance += heapq.heappop(payouts)[1]
        user["balance"] = balance.quantize(CENT)
    return slips


def to_document(slip: dict) -> dict:
    doc = dict(slip)
    for key in ("stake", "potential_return", "payout"):
        doc[key] = Decimal128(str(slip[key]))
    return doc


def write_mongo(slips: list) -> int:
    db = mongo_conn.get_db()
    docs = [to_document(s) for s in slips]
    for start in range(0, len(docs), 1000):
        db.betslips.insert_many(docs[start:start + 1000], ordered=False)
    return len(docs)


def write_cassandra(slips: list) -> int:
    session = cassandra_conn.get_session()
    statement = session.prepare(
        "INSERT INTO predictions_by_match (match_id, hour_bucket, placed_at, slip_id, user_id, username, market, "
        "selection, odds, stake) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
    rows = []
    for s in slips:
        bucket = s["placed_at"].replace(minute=0, second=0, microsecond=0)
        for leg in s["selections"]:
            rows.append((leg["match_id"], bucket, s["placed_at"], s["_id"], s["user_id"], s["username"],
                         leg["market"], leg["selection"], Decimal(str(leg["odds"])), s["stake"]))
    execute_concurrent_with_args(session, statement, rows, concurrency=64, raise_on_first_error=True)
    return len(rows)


def write_dgraph(slips: list, user_uids: dict, match_uids: dict) -> dict:
    nodes = []
    for s in slips:
        nodes.append((s["_id"], "Prediction", {"slip_id": s["_id"], "placed_at": s["placed_at"], "outcome": s["status"]}))
        for i, leg in enumerate(s["selections"]):
            nodes.append((f"{s['_id']}:{i}", "Pick", {"market": leg["market"], "selection": leg["selection"],
                                                      "result": leg["result"]}))
    uids = dgraph_bulk.create_nodes(nodes)
    edges = []
    for s in slips:
        edges.append((user_uids[s["user_id"]], "made", uids[s["_id"]]))
        for i, leg in enumerate(s["selections"]):
            pick = uids[f"{s['_id']}:{i}"]
            edges.append((uids[s["_id"]], "has_pick", pick))
            edges.append((pick, "on_match", match_uids[leg["match_id"]]))
    dgraph_bulk.add_edges(edges)
    return {s["_id"]: uids[s["_id"]] for s in slips}
