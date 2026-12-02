from datetime import datetime

from statsphere.connections import dgraph_conn


def literal(value) -> str:
    if isinstance(value, bool):
        return '"true"' if value else '"false"'
    if isinstance(value, datetime):
        return '"' + value.strftime("%Y-%m-%dT%H:%M:%SZ") + '"'
    text = str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "")
    return f'"{text}"'


def _mutate(lines: list) -> dict:
    if not lines:
        return {}
    txn = dgraph_conn.get_client().txn()
    response = txn.mutate(set_nquads="\n".join(lines), commit_now=True)
    return dict(response.uids)


def create_nodes(nodes: list, batch_size: int = 400) -> dict:
    uids = {}
    for start in range(0, len(nodes), batch_size):
        lines, labels = [], {}
        for offset, (key, dgraph_type, predicates) in enumerate(nodes[start:start + batch_size]):
            label = f"n{start + offset}"
            labels[label] = key
            lines.append(f'_:{label} <dgraph.type> "{dgraph_type}" .')
            for predicate, value in predicates.items():
                if value is None:
                    continue
                lines.append(f"_:{label} <{predicate}> {literal(value)} .")
        created = _mutate(lines)
        for label, key in labels.items():
            uids[key] = created[label]
    return uids


def add_edges(edges: list, batch_size: int = 5000) -> int:
    for start in range(0, len(edges), batch_size):
        _mutate([f"<{s}> <{p}> <{o}> ." for s, p, o in edges[start:start + batch_size]])
    return len(edges)


def count_type(dgraph_type: str) -> int:
    data = dgraph_conn.query(f"{{ q(func: type({dgraph_type})) {{ total: count(uid) }} }}")
    return data["q"][0]["total"] if data.get("q") else 0


def count_edges(predicate: str) -> int:
    data = dgraph_conn.query(f"{{ q(func: has({predicate})) {{ c: count({predicate}) }} }}")
    return sum(row.get("c", 0) for row in data.get("q", []))
