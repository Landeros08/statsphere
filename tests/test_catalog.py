from statsphere import evidence
from statsphere.config import settings
from statsphere.queries import mongo_queries
from tests.helpers import ok, season_goals, ts

MARKETS = {"1X2", "OU_2_5", "BTTS"}


def test_fr07_competitions(api, db):
    comps = ok(api.get("/competitions"))
    assert len(comps) == 1
    comp = comps[0]
    assert "Bundesliga" in comp["name"] and "2023" in comp["season_name"]
    assert comp["matches_available"] == 34 == db.matches.count_documents({})


def test_fr08_matches_by_status(api, db):
    rows = ok(api.get("/matches", status="scheduled"))
    assert rows and len(rows) == db.matches.count_documents({"status": "scheduled"})
    assert all(r["status"] == "scheduled" for r in rows)
    kickoffs = [ts(r["kickoff"]) for r in rows]
    assert kickoffs == sorted(kickoffs)
    assert all("lineups" not in r for r in rows)
    plan = evidence.summarize(evidence.explain_find(
        "matches", {"competition.competition_id": settings.statsbomb_competition_id,
                    "competition.season_id": settings.statsbomb_season_id, "status": "scheduled"},
        {"kickoff": 1}, {"lineups": 0, "goal_rates": 0}))
    assert "IXSCAN" in plan["stages"] and "i3_competition_status_kickoff" in plan["indexes"]
    assert "SORT" not in plan["stages"]
    assert plan["docs_examined"] == plan["n_returned"] == len(rows)
    assert api.get("/matches", status="cancelled").status_code == 400


def test_fr09_match_detail(api, plan, finished_match):
    scheduled = ok(api.get(f"/matches/{plan['betting'][0]['_id']}"))
    finished = ok(api.get(f"/matches/{finished_match['_id']}"))
    for match in (scheduled, finished):
        assert match["lineups"]["home"] and match["lineups"]["away"]
        assert {m["k"] for m in match["markets"]} == MARKETS
        assert all(s["odds"] > 1 for m in match["markets"] for s in m["selections"])
    assert finished["final_stats"]["home_score"] >= 0
    assert not scheduled.get("final_stats")
    assert api.get("/matches/0").status_code == 404


def test_fr10_team_form(api, db):
    team = ok(api.get("/teams/904"))
    assert team["name"] == "Bayer Leverkusen" and len(team["squad"]) > 11
    results = team["last_results"]
    assert len(results) == 5
    kickoffs = [ts(r["kickoff"]) for r in results]
    assert kickoffs == sorted(kickoffs, reverse=True)
    for r in results:
        expected = "W" if r["goals_for"] > r["goals_against"] else "L" if r["goals_for"] < r["goals_against"] else "D"
        assert r["result"] == expected
    newest = db.matches.find_one({"team_ids": "904", "status": "finished"}, sort=[("kickoff", -1)])
    assert results[0]["_id"] == newest["_id"]
    plan = evidence.summarize(evidence.explain_aggregate("matches", mongo_queries.team_form_pipeline("904")))
    assert "i4_team_kickoff" in plan["indexes"] and "COLLSCAN" not in plan["stages"]


def test_fr11_player_totals(api, db, replayed):
    assert replayed["scorers"], "the replayed match has no goals by players"
    for player_id, goals in replayed["scorers"].items():
        assert season_goals(db, player_id) == replayed["goals_before"][player_id] + goals
        page = ok(api.get(f"/players/{player_id}"))
        season = next(s for s in page["season_stats"] if s["season_id"] == settings.statsbomb_season_id)
        assert season["goals"] == replayed["goals_before"][player_id] + goals


def test_fr12_prefix_search(api):
    for prefix in ("bay", "FLO"):
        found = ok(api.get("/search", q=prefix))
        names = [t["name"] for t in found["teams"]] + [p["name"] for p in found["players"]]
        assert names, f"no results for {prefix}"
        assert all(n.lower().startswith(prefix.lower()) for n in names)
    for collection, prefix in (("teams", "bay"), ("players", "flo")):
        plan = evidence.summarize(evidence.explain_find(collection, {"name_lower": {"$regex": f"^{prefix}"}}, limit=10))
        assert "IXSCAN" in plan["stages"] and "i8_name_lower" in plan["indexes"]
        assert plan["keys_examined"] <= plan["n_returned"] + 1
    assert api.get("/search", q="b").status_code == 400
