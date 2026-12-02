import uuid
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from cassandra.util import Date as CqlDate
from cassandra.util import uuid_from_time

from statsphere.connections import cassandra_conn

_prepared = {}


def _stmt(cql: str):
    if cql not in _prepared:
        _prepared[cql] = cassandra_conn.get_session().prepare(cql)
    return _prepared[cql]


def _value(v):
    if isinstance(v, CqlDate):
        return v.date().isoformat()
    if isinstance(v, Mapping):
        return {str(k): _value(x) for k, x in v.items()}
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, date) and not isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, datetime) and v.tzinfo is None:
        return v.replace(tzinfo=timezone.utc)
    return v


def _rows(result) -> list:
    return [{k: _value(v) for k, v in row._asdict().items()} for row in result]


def _execute(cql: str, params: tuple):
    return cassandra_conn.get_session().execute(_stmt(cql), params)


def timeline(match_id: str, after_period: int = 0, after_index: int = -1, limit: int = 50) -> list:
    return _rows(_execute(
        "SELECT period, event_index, minute, second, event_type, team_name, player_name, outcome, xg "
        "FROM events_by_match WHERE match_id = ? AND (period, event_index) > (?, ?) LIMIT ?",
        (match_id, after_period, after_index, limit)))


def events_by_type(match_id: str, event_type: str) -> list:
    return _rows(_execute(
        "SELECT period, event_index, minute, team_id, player_id, player_name, location_x, location_y, end_x, end_y, "
        "outcome, xg FROM events_by_match_type WHERE match_id = ? AND event_type = ?", (match_id, event_type)))


def player_events(player_id: str, season_id: str, limit: int = 100) -> list:
    return _rows(_execute(
        "SELECT match_date, match_id, event_index, minute, event_type, outcome, xg, opponent "
        "FROM events_by_player_season WHERE player_id = ? AND season_id = ? LIMIT ?", (player_id, season_id, limit)))


def match_state(match_id: str):
    rows = _rows(_execute(
        "SELECT match_id, home_team, away_team, home_score, away_score, period, minute, second, status, "
        "replay_speed, last_event_index, updated_at FROM match_state WHERE match_id = ?", (match_id,)))
    return rows[0] if rows else None


def team_stats(match_id: str) -> dict:
    out = {}
    for row in _rows(_execute("SELECT team_id, stat_name, value FROM team_stats_by_match WHERE match_id = ?", (match_id,))):
        out.setdefault(row["team_id"], {})[row["stat_name"]] = row["value"]
    return out


def scoreboard(day: date) -> list:
    return _rows(_execute(
        "SELECT kickoff, match_id, home_team, away_team, home_score, away_score, minute, status "
        "FROM scoreboard_by_date WHERE match_date = ?", (day,)))


def odds_history(match_id: str, market: str) -> list:
    return _rows(_execute(
        "SELECT match_minute, selection, odds, implied_prob, is_simulated FROM odds_by_match_market "
        "WHERE match_id = ? AND market = ?", (match_id, market)))


def odds_latest(match_id: str) -> list:
    return _rows(_execute(
        "SELECT market, selection, odds, match_minute, updated_at FROM odds_latest_by_match WHERE match_id = ?",
        (match_id,)))


def hour_bucket(moment: datetime) -> datetime:
    return moment.replace(minute=0, second=0, microsecond=0)


def prediction_feed(match_id: str, limit: int = 20, now: datetime = None) -> list:
    bucket = hour_bucket(now or datetime.now(timezone.utc))
    cql = ("SELECT placed_at, slip_id, user_id, username, market, selection, odds, stake FROM predictions_by_match "
           "WHERE match_id = ? AND hour_bucket = ? LIMIT ?")
    rows = _rows(_execute(cql, (match_id, bucket, limit)))
    if len(rows) < limit:
        rows += _rows(_execute(cql, (match_id, bucket - timedelta(hours=1), limit - len(rows))))
    return rows


def activity(user_id: str, day: date, limit: int = 200) -> list:
    return _rows(_execute(
        "SELECT activity_ts, activity_type, entity_type, entity_id, device, details FROM user_activity_by_day "
        "WHERE user_id = ? AND activity_date = ? LIMIT ?", (user_id, day, limit)))


def log_activity(user_id: str, activity_type: str, entity_type: str, entity_id: str, device: str = "cli",
                 details: dict = None, at: datetime = None) -> None:
    at = at or datetime.now(timezone.utc)
    _execute("INSERT INTO user_activity_by_day (user_id, activity_date, activity_ts, activity_id, activity_type, "
             "entity_type, entity_id, device, details) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
             (user_id, at.date(), at, uuid_from_time(at), activity_type, entity_type, entity_id, device,
              {k: str(v) for k, v in (details or {}).items()}))


def add_feed_rows(slip_id: str, user_id: str, username: str, placed_at: datetime, stake: str, legs: list) -> None:
    for leg in legs:
        _execute("INSERT INTO predictions_by_match (match_id, hour_bucket, placed_at, slip_id, user_id, username, "
                 "market, selection, odds, stake) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (leg["match_id"], hour_bucket(placed_at), placed_at, slip_id, user_id, username, leg["market"],
                  leg["selection"], Decimal(str(leg["odds"])), Decimal(stake)))