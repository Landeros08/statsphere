import time
from collections import Counter
from datetime import datetime, timezone

from falcon import testing

from statsphere.config import settings
from statsphere.connections import cassandra_conn
from statsphere.loading import download_statsbomb
from statsphere.replay import match_events


class Api:
    def __init__(self):
        from statsphere.api.app import app
        self.client = testing.TestClient(app)

    @staticmethod
    def _clean(params):
        return {k: v for k, v in (params or {}).items() if v is not None}

    def get(self, path, **params):
        return self.client.simulate_get(path, params=self._clean(params))

    def post(self, path, body=None):
        return self.client.simulate_post(path, json=body or {})

    def put(self, path, body=None):
        return self.client.simulate_put(path, json=body or {})

    def patch(self, path, body=None):
        return self.client.simulate_patch(path, json=body or {})

    def delete(self, path):
        return self.client.simulate_delete(path)


def ok(result, status=200):
    assert result.status_code == status, f"{result.status_code} {result.text[:300]}"
    return result.json


def ts(value) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def wait_until(condition, timeout: float, what: str, every: float = 0.5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = condition()
        if value:
            return value
        time.sleep(every)
    raise AssertionError(f"Timed out after {timeout}s waiting for {what}")


def source_events(match_id: str) -> list:
    return download_statsbomb.read_events(match_id)


def source_goals(match: dict) -> dict:
    goals = Counter()
    for ev in source_events(match["_id"]):
        team = match_events.goal_team(ev)
        if team:
            goals[team] += 1
    return {"home": goals[match["home_team"]["team_id"]], "away": goals[match["away_team"]["team_id"]]}


def scorers(match_id: str) -> Counter:
    found = Counter()
    for ev in source_events(match_id):
        if ev["type"]["name"] == "Shot" and ev["period"] < 5 and ev["shot"]["outcome"]["name"] == "Goal":
            found[str(ev["player"]["id"])] += 1
    return found


def written_goals(match: dict) -> dict:
    session = cassandra_conn.get_session()
    goals = Counter()
    for row in session.execute("SELECT team_id, period, outcome FROM events_by_match_type "
                               "WHERE match_id = %s AND event_type = 'Shot'", (match["_id"],)):
        if row.outcome == "Goal" and row.period < 5:
            goals[row.team_id] += 1
    for row in session.execute("SELECT team_id FROM events_by_match_type "
                               "WHERE match_id = %s AND event_type = 'Own Goal For'", (match["_id"],)):
        goals[row.team_id] += 1
    return {"home": goals[match["home_team"]["team_id"]], "away": goals[match["away_team"]["team_id"]]}


def state(match_id: str):
    from statsphere.queries import cassandra_queries
    return cassandra_queries.match_state(match_id)


def season_goals(db, player_id: str) -> int:
    player = db.players.find_one({"_id": player_id}, {"season_stats": 1})
    for s in (player or {}).get("season_stats", []):
        if s["season_id"] == settings.statsbomb_season_id:
            return int(s["goals"])
    return 0


def winner_selection(goals: dict) -> str:
    if goals["home"] > goals["away"]:
        return "HOME"
    return "AWAY" if goals["away"] > goals["home"] else "DRAW"
