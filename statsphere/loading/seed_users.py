import unicodedata
from datetime import timedelta
from decimal import Decimal

from bson.decimal128 import Decimal128

from statsphere import ids
from statsphere.connections import mongo_conn
from statsphere.loading import dgraph_bulk

FIRST_NAMES = ["Alejandro", "Santiago", "Sofia", "Mateo", "Valentina", "Diego", "Camila", "Lucas", "Mariana",
               "Daniel", "Lena", "Jonas", "Emma", "Felix", "Hannah", "Paul", "Mia", "Leon", "Clara", "Noah",
               "Andrea", "Pablo", "Lucia", "Javier", "Carmen", "Hugo", "Elena", "Marco", "Giulia", "Luca",
               "Olivia", "Ethan", "Ava", "Liam", "Chloe", "Ryan", "Isabel", "Tomas", "Renata", "Emilio",
               "Fernanda", "Ricardo", "Ximena", "Bruno", "Daniela", "Gabriel", "Paula", "Nicolas", "Laura", "Adrian"]
LAST_NAMES = ["Garcia", "Martinez", "Lopez", "Hernandez", "Gonzalez", "Perez", "Ramirez", "Torres", "Flores",
              "Rivera", "Muller", "Schmidt", "Schneider", "Fischer", "Weber", "Wagner", "Becker", "Hoffmann",
              "Rossi", "Bianchi", "Smith", "Johnson", "Brown", "Silva", "Santos", "Moreno", "Navarro", "Castro",
              "Ortega", "Vargas", "Mendoza", "Ruiz", "Diaz", "Jimenez", "Romero", "Alvarez", "Vega", "Rojas"]
COUNTRIES = [("MX", 30), ("DE", 20), ("ES", 10), ("US", 10), ("CO", 6), ("AR", 6), ("GB", 6), ("FR", 4),
             ("BR", 4), ("NL", 4)]
BIOS = ["Football data fan.", "Here for the xG.", "Leverkusen since day one.", "I only bet on unders.",
        "Parlays are my weakness.", "Weekend analyst.", "Bundesliga every Saturday.", "Trust the numbers.", "", "", ""]
TEAM_MEMBERS = [
    {"username": "alex_lnd", "display_name": "Alejandro Landeros", "country": "MX"},
    {"username": "santi_fh", "display_name": "Santiago Ferrer", "country": "MX"},
]


def _ascii(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def _pick_teams(rng, team_ids: list, focus: str) -> list:
    count = rng.choices([1, 2, 3], weights=[50, 35, 15])[0]
    weights = [6 if t == focus else 1 for t in team_ids]
    chosen = []
    while len(chosen) < count:
        t = rng.choices(team_ids, weights=weights)[0]
        if t not in chosen:
            chosen.append(t)
    return chosen


def generate(rng, catalog: dict, now, count: int = 200, inactive: int = 4) -> list:
    team_ids = sorted(catalog["teams"])
    focus = "904"
    countries = [c for c, _ in COUNTRIES]
    country_weights = [w for _, w in COUNTRIES]
    users, taken = [], set()
    for i in range(count):
        if i < len(TEAM_MEMBERS):
            member = TEAM_MEMBERS[i]
            username, display, country = member["username"], member["display_name"], member["country"]
            favorites = [focus] if i == 0 else [focus, "169"]
        else:
            first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
            base = f"{_ascii(first)}_{_ascii(last)[:5]}"
            username = base
            while username in taken:
                username = f"{base}{rng.randint(1, 99)}"
            display = f"{first} {last}"
            country = rng.choices(countries, weights=country_weights)[0]
            favorites = _pick_teams(rng, team_ids, focus)
        taken.add(username)
        users.append({
            "_id": ids.user_id(username),
            "username": username,
            "email": f"{username}@statsphere.test",
            "display_name": display,
            "country": country,
            "bio": rng.choice(BIOS),
            "status": "active",
            "created_at": now - timedelta(days=rng.uniform(32, 90), minutes=rng.randint(0, 1440)),
            "favorite_teams": favorites,
            "odds_format": rng.choices(["decimal", "american"], weights=[85, 15])[0],
            "language": rng.choices(["en", "es"], weights=[60, 40])[0],
            "balance": Decimal("1000.00"),
            "stats": {"slips_placed": 0, "slips_won": 0, "slips_lost": 0, "total_staked": Decimal("0.00"),
                      "total_returned": Decimal("0.00"), "followers_count": 0, "following_count": 0},
            "active_slips": [],
        })
    for user in rng.sample(users[len(TEAM_MEMBERS):], inactive):
        user["status"] = "inactive"
    return users


def to_document(user: dict, catalog: dict) -> dict:
    stats = dict(user["stats"])
    stats["total_staked"] = Decimal128(str(stats["total_staked"]))
    stats["total_returned"] = Decimal128(str(stats["total_returned"]))
    doc = {
        "_id": user["_id"],
        "username": user["username"],
        "email": user["email"],
        "display_name": user["display_name"],
        "country": user["country"],
        "status": user["status"],
        "created_at": user["created_at"],
        "balance": Decimal128(str(user["balance"])),
        "preferences": {
            "odds_format": user["odds_format"],
            "language": user["language"],
            "favorite_teams": [{"team_id": t, "name": catalog["teams"][t]["name"]} for t in user["favorite_teams"]],
            "favorite_competitions": [catalog["competition"]["_id"]],
            "notifications": {"match_start": True, "slip_settled": True, "new_follower": False},
        },
        "stats": stats,
        "active_slips": [
            {"slip_id": s["_id"], "type": s["type"], "legs": len(s["selections"]),
             "stake": Decimal128(str(s["stake"])), "total_odds": s["total_odds"], "placed_at": s["placed_at"]}
            for s in user["active_slips"]
        ],
    }
    if user["bio"]:
        doc["bio"] = user["bio"]
    return doc


def write_mongo(users: list, catalog: dict) -> int:
    mongo_conn.get_db().users.insert_many([to_document(u, catalog) for u in users])
    return len(users)


def write_dgraph(users: list, team_uids: dict) -> dict:
    nodes = [(u["_id"], "User", {"user_id": u["_id"], "username": u["username"], "country": u["country"],
                                 "is_active": u["status"] == "active"}) for u in users]
    user_uids = dgraph_bulk.create_nodes(nodes)
    edges = [(user_uids[u["_id"]], "favorite_team", team_uids[t]) for u in users for t in u["favorite_teams"]]
    dgraph_bulk.add_edges(edges)
    return user_uids
