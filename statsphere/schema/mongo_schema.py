from pymongo import ASCENDING, DESCENDING, IndexModel
from pymongo.errors import CollectionInvalid

from statsphere.connections import mongo_conn

MARKETS = ["1X2", "OU_2_5", "BTTS"]
RESULTS = ["pending", "won", "lost"]

USERS_VALIDATOR = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["_id", "username", "email", "country", "balance", "status", "created_at"],
        "properties": {
            "_id": {"bsonType": "string", "pattern": "^u_"},
            "username": {"bsonType": "string", "pattern": "^[a-z0-9_]{3,20}$"},
            "email": {"bsonType": "string", "pattern": r"^[^@\s]+@[^@\s]+\.[^@\s]+$"},
            "display_name": {"bsonType": "string", "maxLength": 50},
            "country": {"bsonType": "string", "minLength": 2, "maxLength": 2},
            "bio": {"bsonType": "string", "maxLength": 280},
            "avatar_url": {"bsonType": "string"},
            "balance": {"bsonType": "decimal", "minimum": 0},
            "status": {"enum": ["active", "inactive"]},
            "created_at": {"bsonType": "date"},
            "preferences": {
                "bsonType": "object",
                "properties": {
                    "odds_format": {"enum": ["decimal", "american"]},
                    "language": {"enum": ["en", "es"]},
                    "favorite_teams": {"bsonType": "array", "maxItems": 5},
                    "favorite_competitions": {"bsonType": "array", "maxItems": 5},
                    "notifications": {"bsonType": "object"},
                },
            },
            "stats": {"bsonType": "object"},
            "active_slips": {"bsonType": "array", "maxItems": 20},
        },
    }
}

BETSLIPS_VALIDATOR = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["_id", "user_id", "username", "type", "stake", "total_odds",
                     "potential_return", "payout", "status", "placed_at", "selections"],
        "properties": {
            "_id": {"bsonType": "string", "pattern": "^b_"},
            "user_id": {"bsonType": "string", "pattern": "^u_"},
            "username": {"bsonType": "string"},
            "type": {"enum": ["single", "parlay"]},
            "stake": {"bsonType": "decimal", "minimum": 0, "exclusiveMinimum": True},
            "total_odds": {"bsonType": "double", "minimum": 1.01},
            "potential_return": {"bsonType": "decimal", "minimum": 0},
            "payout": {"bsonType": "decimal", "minimum": 0},
            "status": {"enum": RESULTS},
            "placed_at": {"bsonType": "date"},
            "settled_at": {"bsonType": ["date", "null"]},
            "selections": {
                "bsonType": "array",
                "minItems": 1,
                "maxItems": 5,
                "items": {
                    "bsonType": "object",
                    "required": ["match_id", "market", "selection", "odds", "result"],
                    "properties": {
                        "match_id": {"bsonType": "string"},
                        "home_team": {"bsonType": "string"},
                        "away_team": {"bsonType": "string"},
                        "kickoff": {"bsonType": "date"},
                        "market": {"enum": MARKETS},
                        "selection": {"enum": ["HOME", "DRAW", "AWAY", "OVER", "UNDER", "YES", "NO"]},
                        "odds": {"bsonType": "double", "minimum": 1.01},
                        "result": {"enum": RESULTS},
                    },
                },
            },
        },
    }
}

MATCHES_VALIDATOR = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["_id", "competition", "kickoff", "status", "home_team", "away_team", "team_ids"],
        "properties": {
            "_id": {"bsonType": "string"},
            "competition": {"bsonType": "object", "required": ["competition_id", "season_id", "name"]},
            "kickoff": {"bsonType": "date"},
            "original_date": {"bsonType": "date"},
            "status": {"enum": ["scheduled", "live", "paused", "finished"]},
            "home_team": {"bsonType": "object", "required": ["team_id", "name"]},
            "away_team": {"bsonType": "object", "required": ["team_id", "name"]},
            "team_ids": {"bsonType": "array", "minItems": 2, "maxItems": 2},
            "lineups": {"bsonType": "object"},
            "markets": {
                "bsonType": "array",
                "items": {
                    "bsonType": "object",
                    "required": ["k", "selections"],
                    "properties": {"k": {"enum": MARKETS}, "selections": {"bsonType": "array"}},
                },
            },
            "final_stats": {"bsonType": ["object", "null"]},
        },
    }
}

TEAMS_VALIDATOR = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["_id", "name", "name_lower"],
        "properties": {
            "_id": {"bsonType": "string"},
            "name": {"bsonType": "string"},
            "name_lower": {"bsonType": "string"},
            "squad": {"bsonType": "array"},
        },
    }
}

PLAYERS_VALIDATOR = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["_id", "name", "name_lower", "team_id"],
        "properties": {
            "_id": {"bsonType": "string"},
            "name": {"bsonType": "string"},
            "name_lower": {"bsonType": "string"},
            "team_id": {"bsonType": "string"},
            "season_stats": {"bsonType": "array"},
        },
    }
}

COMPETITIONS_VALIDATOR = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["_id", "competition_id", "season_id", "name", "season_name"],
    }
}

OUTBOX_VALIDATOR = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": ["target", "operation", "entity_id", "status", "attempts", "created_at"],
        "properties": {
            "target": {"enum": ["cassandra", "dgraph", "chroma", "mongodb"]},
            "status": {"enum": ["pending", "done", "failed"]},
            "attempts": {"bsonType": "int", "minimum": 0},
        },
    }
}

COLLECTIONS = {
    "users": (USERS_VALIDATOR, [
        IndexModel([("username", ASCENDING)], unique=True, name="i1_username_unique"),
        IndexModel([("email", ASCENDING)], unique=True, name="i2_email_unique"),
    ]),
    "competitions": (COMPETITIONS_VALIDATOR, []),
    "matches": (MATCHES_VALIDATOR, [
        IndexModel([("competition.competition_id", ASCENDING), ("competition.season_id", ASCENDING),
                    ("status", ASCENDING), ("kickoff", ASCENDING)], name="i3_competition_status_kickoff"),
        IndexModel([("team_ids", ASCENDING), ("kickoff", DESCENDING)], name="i4_team_kickoff"),
    ]),
    "teams": (TEAMS_VALIDATOR, [
        IndexModel([("name_lower", ASCENDING)], name="i8_name_lower"),
    ]),
    "players": (PLAYERS_VALIDATOR, [
        IndexModel([("name_lower", ASCENDING)], name="i8_name_lower"),
        IndexModel([("team_id", ASCENDING)], name="players_team_id"),
    ]),
    "betslips": (BETSLIPS_VALIDATOR, [
        IndexModel([("user_id", ASCENDING), ("status", ASCENDING), ("placed_at", DESCENDING)],
                   name="i5_user_status_placed"),
        IndexModel([("selections.match_id", ASCENDING)],
                   partialFilterExpression={"status": "pending"}, name="i6_pending_by_match"),
        IndexModel([("status", ASCENDING), ("settled_at", DESCENDING)], name="i7_status_settled"),
    ]),
    "sync_outbox": (OUTBOX_VALIDATOR, [
        IndexModel([("status", ASCENDING), ("created_at", ASCENDING)], name="i9_status_created"),
        IndexModel([("completed_at", ASCENDING)], expireAfterSeconds=604800, name="i9_completed_ttl"),
    ]),
}


def create() -> None:
    db = mongo_conn.get_db()
    for name, (validator, indexes) in COLLECTIONS.items():
        try:
            db.create_collection(name, validator=validator, validationLevel="strict", validationAction="error")
        except CollectionInvalid:
            db.command("collMod", name, validator=validator, validationLevel="strict", validationAction="error")
        if indexes:
            db[name].create_indexes(indexes)


def drop() -> None:
    client = mongo_conn.get_client()
    client.drop_database(mongo_conn.get_db().name)


def describe() -> list:
    db = mongo_conn.get_db()
    existing = set(db.list_collection_names())
    infos = {c["name"]: c for c in db.list_collections()}
    report = []
    for name in COLLECTIONS:
        if name not in existing:
            report.append((name, False, False, []))
            continue
        has_validator = "validator" in infos[name].get("options", {})
        index_names = [i["name"] for i in db[name].list_indexes() if i["name"] != "_id_"]
        report.append((name, True, has_validator, index_names))
    return report
