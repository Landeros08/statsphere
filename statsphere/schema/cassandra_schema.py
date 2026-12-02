from pathlib import Path

from statsphere.config import settings
from statsphere.connections import cassandra_conn

CQL_FILE = Path(__file__).with_name("cassandra_schema.cql")

EXPECTED_TABLES = [
    "events_by_match",
    "events_by_match_type",
    "events_by_player_season",
    "match_state",
    "team_stats_by_match",
    "scoreboard_by_date",
    "odds_by_match_market",
    "odds_latest_by_match",
    "predictions_by_match",
    "user_activity_by_day",
]


def _statements() -> list:
    text = CQL_FILE.read_text(encoding="utf-8")
    return [s.strip() for s in text.split(";") if s.strip()]


def create() -> None:
    session = cassandra_conn.get_session(use_keyspace=False)
    session.execute(
        f"CREATE KEYSPACE IF NOT EXISTS {settings.cassandra_keyspace} "
        f"WITH replication = {{'class': 'SimpleStrategy', 'replication_factor': 1}}"
    )
    session.set_keyspace(settings.cassandra_keyspace)
    for statement in _statements():
        session.execute(statement)


def drop() -> None:
    session = cassandra_conn.get_session(use_keyspace=False)
    session.execute(f"DROP KEYSPACE IF EXISTS {settings.cassandra_keyspace}")


def describe() -> list:
    session = cassandra_conn.get_session(use_keyspace=False)
    rows = session.execute(
        "SELECT table_name FROM system_schema.tables WHERE keyspace_name = %s",
        (settings.cassandra_keyspace,),
    )
    existing = {row.table_name for row in rows}
    columns = session.execute(
        "SELECT table_name, column_name, kind, position FROM system_schema.columns WHERE keyspace_name = %s",
        (settings.cassandra_keyspace,),
    )
    keys = {}
    for col in columns:
        if col.kind in ("partition_key", "clustering"):
            keys.setdefault(col.table_name, {"partition_key": [], "clustering": []})
            keys[col.table_name][col.kind].append((col.position, col.column_name))
    report = []
    for table in EXPECTED_TABLES:
        info = keys.get(table, {"partition_key": [], "clustering": []})
        pk = ", ".join(name for _, name in sorted(info["partition_key"]))
        ck = ", ".join(name for _, name in sorted(info["clustering"]))
        report.append((table, table in existing, pk, ck))
    return report
