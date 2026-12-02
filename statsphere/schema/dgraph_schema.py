from pathlib import Path

import pydgraph

from statsphere.connections import dgraph_conn

DQL_FILE = Path(__file__).with_name("dgraph_schema.dql")

EXPECTED_TYPES = ["User", "Team", "Match", "Prediction", "Pick", "Comment"]


def create() -> None:
    schema = DQL_FILE.read_text(encoding="utf-8")
    dgraph_conn.get_client().alter(pydgraph.Operation(schema=schema))


def drop() -> None:
    dgraph_conn.get_client().alter(pydgraph.Operation(drop_all=True))


def describe() -> dict:
    data = dgraph_conn.query("schema {}")
    predicates = [p for p in data.get("schema", []) if not p["predicate"].startswith("dgraph.")]
    types = [t["name"] for t in data.get("types", []) if not t["name"].startswith("dgraph.")]
    return {
        "predicates": len(predicates),
        "indexed": sum(1 for p in predicates if p.get("index")),
        "upsert": sorted(p["predicate"] for p in predicates if p.get("upsert")),
        "reverse": sorted(p["predicate"] for p in predicates if p.get("reverse")),
        "count": sorted(p["predicate"] for p in predicates if p.get("count")),
        "types": [t for t in EXPECTED_TYPES if t in types],
        "missing_types": [t for t in EXPECTED_TYPES if t not in types],
    }
