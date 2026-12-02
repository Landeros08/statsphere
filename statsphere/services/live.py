from datetime import date, datetime, timezone

from statsphere.config import settings
from statsphere.queries import cassandra_queries, mongo_queries
from statsphere.replay import control
from statsphere.services.errors import BadRequest, NotFound

MARKETS = ("1X2", "OU_2_5", "BTTS")
CARDS = ("Yellow Card", "Second Yellow", "Red Card")
EVENT_TYPES = {"shots": "Shot", "goals": "Shot", "cards": "Foul Committed", "substitutions": "Substitution"}


def _require_match(match_id: str) -> dict:
    match = mongo_queries.match_by_id(match_id)
    if match is None:
        raise NotFound(f"Match {match_id} does not exist")
    return match


def replay(match_id: str, action: str, speed: int = None) -> dict:
    try:
        if action == "start":
            return control.start(match_id, int(speed or 60))
        if action == "pause":
            return control.pause(match_id)
        if action == "resume":
            return control.resume(match_id)
        if action == "stop":
            return control.stop(match_id)
        if action == "speed":
            return control.set_speed(match_id, int(speed or 0))
    except control.ReplayError as error:
        raise BadRequest(str(error))
    raise BadRequest("action must be start, pause, resume, stop or speed")


def live_state(match_id: str) -> dict:
    _require_match(match_id)
    state = cassandra_queries.match_state(match_id)
    if state is None:
        raise NotFound(f"No live state for match {match_id}")
    return state


def timeline(match_id: str, after_period: int = 0, after_index: int = -1, limit: int = 50) -> dict:
    _require_match(match_id)
    limit = max(1, min(int(limit), 200))
    rows = cassandra_queries.timeline(match_id, int(after_period), int(after_index), limit)
    cursor = {"after_period": rows[-1]["period"], "after_index": rows[-1]["event_index"]} if len(rows) == limit else None
    return {"events": rows, "next": cursor}


def events_of_type(match_id: str, kind: str) -> list:
    _require_match(match_id)
    key = kind.lower()
    if key in EVENT_TYPES:
        rows = cassandra_queries.events_by_type(match_id, EVENT_TYPES[key])
        if key == "goals":
            rows = [r for r in rows if r["outcome"] == "Goal"]
        if key == "cards":
            rows = rows + cassandra_queries.events_by_type(match_id, "Bad Behaviour")
            rows = [r for r in rows if r["outcome"] in CARDS]
        return rows
    return cassandra_queries.events_by_type(match_id, kind)


def team_stats(match_id: str) -> dict:
    match = _require_match(match_id)
    stats = cassandra_queries.team_stats(match_id)
    return {"home": {"team": match["home_team"]["name"], **stats.get(match["home_team"]["team_id"], {})},
            "away": {"team": match["away_team"]["name"], **stats.get(match["away_team"]["team_id"], {})}}


def player_events(player_id: str, season_id: str = None, limit: int = 100) -> list:
    if mongo_queries.player_by_id(player_id) is None:
        raise NotFound(f"Player {player_id} does not exist")
    return cassandra_queries.player_events(player_id, season_id or settings.statsbomb_season_id, int(limit))


def scoreboard(day: str = None) -> list:
    try:
        target = date.fromisoformat(day) if day else datetime.now(timezone.utc).date()
    except ValueError:
        raise BadRequest("date must be YYYY-MM-DD")
    return cassandra_queries.scoreboard(target)


def odds(match_id: str) -> list:
    _require_match(match_id)
    return cassandra_queries.odds_latest(match_id)


def odds_history(match_id: str, market: str) -> list:
    _require_match(match_id)
    if market not in MARKETS:
        raise BadRequest(f"market must be one of {', '.join(MARKETS)}")
    return cassandra_queries.odds_history(match_id, market)


def shot_map(match_id: str) -> list:
    _require_match(match_id)
    return cassandra_queries.events_by_type(match_id, "Shot")
