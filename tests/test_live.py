from datetime import datetime, timezone

from statsphere.replay import match_events
from statsphere.services.live import CARDS
from tests.helpers import ok, state, ts


def test_fr13_replay_control(db, background):
    assert background["started"]["status"] == "starting"
    assert background["statuses"] == ["live", "paused", "live", "finished"]
    match = db.matches.find_one({"_id": background["match"]["_id"]})
    assert match["status"] == "finished" and match["final_stats"] is not None
    assert background["restart_status"] == 400


def test_fr14_live_score(background):
    samples = background["samples"]
    assert len(samples) >= 2
    for a, b in zip(samples, samples[1:]):
        assert b["minute"] >= a["minute"] and b["home"] >= a["home"] and b["away"] >= a["away"]
    paused = background["snapshot"]["state"]
    assert paused["status"] == "paused"
    assert {"home": paused["home_score"], "away": paused["away_score"]} == background["snapshot"]["written"]
    final = background["final"]
    assert {"home": final["home_score"], "away": final["away_score"]} == background["final_written"]
    assert background["final_written"] == background["goals"]


def test_fr15_timeline_pages(api, replayed):
    mid = replayed["match"]["_id"]
    rows, cursor, pages = [], {"after_period": 0, "after_index": -1}, 0
    while cursor:
        page = ok(api.get(f"/matches/{mid}/events", limit=50, **cursor))
        assert len(page["events"]) <= 50
        rows += page["events"]
        cursor = page["next"]
        pages += 1
    keys = [(r["period"], r["event_index"]) for r in rows]
    assert keys == sorted(keys) and len(set(keys)) == len(keys)
    indexes = [r["event_index"] for r in rows]
    assert all(b > a for a, b in zip(indexes, indexes[1:]))
    assert sorted(indexes) == sorted(ev["index"] for ev in replayed["events"])
    assert len(rows) == len(replayed["events"]) and pages >= len(rows) // 50


def test_fr16_events_by_type(api, replayed):
    mid = replayed["match"]["_id"]
    shots = ok(api.get(f"/matches/{mid}/events", type="Shot"))
    expected = [ev for ev in replayed["events"] if ev["type"]["name"] == "Shot"]
    assert len(shots) == len(expected) > 0
    assert {r["event_index"] for r in shots} == {ev["index"] for ev in expected}
    cards = ok(api.get(f"/matches/{mid}/events", type="cards"))
    expected_cards = [ev for ev in replayed["events"] if match_events.card(ev) in CARDS]
    assert len(cards) == len(expected_cards)
    assert all(r["outcome"] in CARDS for r in cards)
    goals = ok(api.get(f"/matches/{mid}/events", type="goals"))
    assert all(r["outcome"] == "Goal" for r in goals)


def test_fr17_team_counters(api, replayed):
    match = replayed["match"]
    stats = ok(api.get(f"/matches/{match['_id']}/stats"))
    shots = ok(api.get(f"/matches/{match['_id']}/events", type="Shot"))
    for side in ("home", "away"):
        team_id = match[f"{side}_team"]["team_id"]
        assert stats[side]["shots"] == sum(1 for r in shots if r["team_id"] == team_id)
        assert stats[side]["shots"] == match["final_stats"][side]["shots"]


def test_fr18_player_events(api, replayed):
    mid = replayed["match"]["_id"]
    player_id = next(iter(replayed["scorers"]))
    rows = ok(api.get(f"/players/{player_id}/events", limit=5000))
    assert rows
    dates = [r["match_date"] for r in rows]
    assert dates == sorted(dates, reverse=True)
    in_match = [r for r in rows if r["match_id"] == mid]
    expected = [ev for ev in replayed["events"] if str(ev.get("player", {}).get("id")) == player_id]
    assert len(in_match) == len(expected)
    assert {r["event_index"] for r in in_match} == {ev["index"] for ev in expected}


def test_fr19_scoreboard(api, replayed, background):
    rows = ok(api.get("/scoreboard", date=datetime.now(timezone.utc).date().isoformat()))
    by_id = {r["match_id"]: r for r in rows}
    first, second = replayed["match"]["_id"], background["match"]["_id"]
    assert first in by_id and second in by_id
    kickoffs = [ts(r["kickoff"]) for r in rows]
    assert kickoffs == sorted(kickoffs)
    assert [r["match_id"] for r in rows].index(first) < [r["match_id"] for r in rows].index(second)
    for mid in (first, second):
        current = state(mid)
        assert (by_id[mid]["home_score"], by_id[mid]["away_score"]) == (current["home_score"], current["away_score"])
        assert by_id[mid]["status"] == "finished"


def test_fr20_current_odds(background, api, replayed):
    snapshot = background["snapshot"]
    assert 0 < len(snapshot["odds"]) <= 7
    for row in snapshot["odds"]:
        last = max(h["match_minute"] for h in snapshot["history"][row["market"]])
        assert row["match_minute"] == last
        same = [h for h in snapshot["history"][row["market"]]
                if h["match_minute"] == last and h["selection"] == row["selection"]]
        assert same and abs(same[0]["odds"] - row["odds"]) < 1e-6
    final = ok(api.get(f"/matches/{replayed['match']['_id']}/odds"))
    assert len(final) == 7 and {r["market"] for r in final} == {"1X2", "OU_2_5", "BTTS"}


def test_fr21_odds_history(api, replayed):
    rows = ok(api.get(f"/matches/{replayed['match']['_id']}/odds/1X2/history"))
    keys = [(r["match_minute"], r["selection"]) for r in rows]
    assert len(keys) == len(set(keys))
    minutes = [r["match_minute"] for r in rows]
    assert minutes == sorted(minutes)
    assert all(r["is_simulated"] for r in rows if r["match_minute"] > 0)
    assert all(not r["is_simulated"] for r in rows if r["match_minute"] == 0)
    per_minute = {}
    for r in rows:
        per_minute.setdefault(r["match_minute"], set()).add(r["selection"])
    assert all(s == {"HOME", "DRAW", "AWAY"} for s in per_minute.values())
    assert max(minutes) >= 90
    assert api.get(f"/matches/{replayed['match']['_id']}/odds/CORNERS/history").status_code == 400


def test_fr22_shot_map(api, replayed):
    shots = ok(api.get(f"/matches/{replayed['match']['_id']}/shots"))
    assert shots
    for s in shots:
        assert s["location_x"] is not None and s["location_y"] is not None
        assert s["xg"] is not None and s["outcome"]
        assert 0 <= s["location_x"] <= 120 and 0 <= s["location_y"] <= 80
