from datetime import datetime

import pydgraph

from statsphere.connections import dgraph_conn
from statsphere.loading.dgraph_bulk import literal


def _query(dql: str, variables: dict) -> dict:
    return dgraph_conn.query(dql, variables)


def _upsert(query: str, set_nquads: str = "", delete_nquads: str = "", cond: str = None) -> None:
    mutation = pydgraph.Mutation(set_nquads=set_nquads.encode() if set_nquads else None,
                                 del_nquads=delete_nquads.encode() if delete_nquads else None, cond=cond)
    txn = dgraph_conn.get_client().txn()
    txn.do_request(pydgraph.Request(query=query, mutations=[mutation], commit_now=True))


def uid_of(predicate: str, value: str):
    rows = _query(f"query q($v: string) {{ q(func: eq({predicate}, $v)) {{ uid }} }}", {"$v": value}).get("q", [])
    return rows[0]["uid"] if rows else None


def upsert_user(user_id: str, username: str, country: str, is_active: bool = True) -> None:
    _upsert(f'{{ u as var(func: eq(user_id, {literal(user_id)})) }}',
            set_nquads="\n".join([f"uid(u) <user_id> {literal(user_id)} .",
                                  f"uid(u) <username> {literal(username)} .",
                                  f"uid(u) <country> {literal(country)} .",
                                  f"uid(u) <is_active> {literal(is_active)} .",
                                  'uid(u) <dgraph.type> "User" .']))


def set_active(user_id: str, is_active: bool) -> None:
    _upsert(f'{{ u as var(func: eq(user_id, {literal(user_id)})) }}',
            set_nquads=f"uid(u) <is_active> {literal(is_active)} .", cond="@if(eq(len(u), 1))")


def set_favorite_teams(user_id: str, team_ids: list) -> None:
    _upsert(f'{{ u as var(func: eq(user_id, {literal(user_id)})) {{ f as favorite_team }} }}',
            delete_nquads="uid(u) <favorite_team> uid(f) .", cond="@if(eq(len(u), 1))")
    if team_ids:
        teams = ", ".join(literal(t) for t in team_ids)
        _upsert(f'{{ u as var(func: eq(user_id, {literal(user_id)})) t as var(func: eq(team_id, [{teams}])) }}',
                set_nquads="uid(u) <favorite_team> uid(t) .", cond="@if(eq(len(u), 1))")


def follows(user_id: str, target_id: str) -> bool:
    data = _query("query q($a: string, $b: string) { q(func: eq(user_id, $a)) { follows @filter(eq(user_id, $b)) { uid } } }",
                  {"$a": user_id, "$b": target_id})
    return bool(data.get("q") and data["q"][0].get("follows"))


def set_follow(user_id: str, target_id: str, on: bool) -> None:
    query = (f'{{ a as var(func: eq(user_id, {literal(user_id)})) '
             f'b as var(func: eq(user_id, {literal(target_id)})) }}')
    nquad = "uid(a) <follows> uid(b) ."
    cond = "@if(eq(len(a), 1) AND eq(len(b), 1))"
    _upsert(query, set_nquads=nquad if on else "", delete_nquads="" if on else nquad, cond=cond)


def network(user_id: str, limit: int = 50) -> dict:
    data = _query(
        "query q($a: string) { me(func: eq(user_id, $a)) { username "
        "following_count: count(follows) followers_count: count(~follows) "
        f"following: follows (first: {int(limit)}) {{ user_id username }} "
        f"followers: ~follows (first: {int(limit)}) {{ user_id username }} }} }}", {"$a": user_id})
    return (data.get("me") or [None])[0]


def suggestions(user_id: str, limit: int = 10) -> list:
    return _query(
        "query q($a: string) { "
        "var(func: eq(user_id, $a)) { ME as uid MYTEAMS as favorite_team F as follows { FOF as follows } } "
        "var(func: uid(FOF)) @filter(NOT uid(F) AND NOT uid(ME) AND eq(is_active, true)) { "
        "shared as count(favorite_team @filter(uid(MYTEAMS))) mutual as count(~follows @filter(uid(F))) "
        "score as math(shared * 1000 + mutual) } "
        f"suggestions(func: uid(score), orderdesc: val(score), first: {int(limit)}) {{ "
        "user_id username shared_teams: val(shared) mutual_follows: val(mutual) } }", {"$a": user_id}).get("suggestions", [])


def feed(user_id: str, limit: int = 20) -> list:
    return _query(
        "query q($a: string) { var(func: eq(user_id, $a)) { follows { P as made } } "
        f"feed(func: uid(P), orderdesc: placed_at, first: {int(limit)}) {{ slip_id placed_at outcome "
        "author: ~made { user_id username } likes: count(~likes) "
        "has_pick { market selection result on_match { match_id } } } }", {"$a": user_id}).get("feed", [])


NETWORK_PICKS = (
    "query q($a: string, $m: string, $k: string) { "
    "var(func: eq(user_id, $a)) { ME as uid N1 as follows { N2 as follows } } "
    "var(func: eq(match_id, $m)) { ON_MATCH as ~on_match @filter(eq(market, $k)) } "
    "var(func: uid(N1, N2)) @filter(NOT uid(ME)) { made { has_pick @filter(uid(ON_MATCH)) { NP as uid } } } "
    "by_selection(func: uid(NP)) @groupby(selection) { count(uid) } "
    "pickers(func: uid(NP)) { selection slip: ~has_pick { slip_id author: ~made { username } } } }")


def network_picks(user_id: str, match_id: str, market: str = "1X2") -> dict:
    data = _query(NETWORK_PICKS, {"$a": user_id, "$m": match_id, "$k": market})
    groups = (data.get("by_selection") or [{}])[0].get("@groupby", [])
    return {"counts": {g["selection"]: g["count"] for g in groups}, "pickers": data.get("pickers", [])}


def network_leaderboard(user_id: str, min_settled: int = 10, limit: int = 20) -> list:
    return _query(
        "query q($a: string) { var(func: eq(user_id, $a)) { F as follows } "
        "var(func: uid(F)) { w as count(made @filter(eq(outcome, \"won\"))) } "
        "var(func: uid(F)) { s as count(made @filter(eq(outcome, \"won\") OR eq(outcome, \"lost\"))) } "
        "var(func: uid(F)) { acc as math(w / max(s, 1.0)) } "
        f"board(func: uid(F), orderdesc: val(acc), first: {int(limit)}) "
        f"@filter(ge(val(s), {int(min_settled)}) AND eq(is_active, true)) {{ "
        "user_id username accuracy: val(acc) won: val(w) settled: val(s) } }", {"$a": user_id}).get("board", [])


def add_prediction(slip_id: str, user_id: str, placed_at: datetime, legs: list) -> None:
    match_ids = sorted({leg["match_id"] for leg in legs})
    blocks = [f'u as var(func: eq(user_id, {literal(user_id)}))']
    for i, mid in enumerate(match_ids):
        blocks.append(f'm{i} as var(func: eq(match_id, {literal(mid)}))')
    lines = ['_:p <dgraph.type> "Prediction" .', f"_:p <slip_id> {literal(slip_id)} .",
             f"_:p <placed_at> {literal(placed_at)} .", '_:p <outcome> "pending" .', "uid(u) <made> _:p ."]
    for i, leg in enumerate(legs):
        m = match_ids.index(leg["match_id"])
        lines += [f'_:k{i} <dgraph.type> "Pick" .', f"_:k{i} <market> {literal(leg['market'])} .",
                  f"_:k{i} <selection> {literal(leg['selection'])} .", f'_:k{i} <result> "pending" .',
                  f"_:p <has_pick> _:k{i} .", f"_:k{i} <on_match> uid(m{m}) ."]
    if uid_of("slip_id", slip_id):
        return
    _upsert("{ " + " ".join(blocks) + " }", set_nquads="\n".join(lines), cond="@if(eq(len(u), 1))")


def like(user_id: str, slip_id: str) -> None:
    _upsert(f'{{ u as var(func: eq(user_id, {literal(user_id)})) p as var(func: eq(slip_id, {literal(slip_id)})) }}',
            set_nquads="uid(u) <likes> uid(p) .", cond="@if(eq(len(u), 1) AND eq(len(p), 1))")


def add_comment(comment_id: str, user_id: str, slip_id: str, text: str, created_at: datetime) -> None:
    _upsert(f'{{ u as var(func: eq(user_id, {literal(user_id)})) p as var(func: eq(slip_id, {literal(slip_id)})) }}',
            set_nquads="\n".join(['_:c <dgraph.type> "Comment" .', f"_:c <comment_id> {literal(comment_id)} .",
                                  f"_:c <text> {literal(text)} .", f"_:c <created_at> {literal(created_at)} .",
                                  "_:c <author> uid(u) .", "_:c <on_prediction> uid(p) ."]),
            cond="@if(eq(len(u), 1) AND eq(len(p), 1))")


def prediction_social(slip_id: str) -> dict:
    data = _query(
        "query q($s: string) { p(func: eq(slip_id, $s)) { slip_id outcome like_count: count(~likes) "
        "author: ~made { username } "
        "comments: ~on_prediction (orderasc: created_at) { comment_id text created_at author { user_id username } } } }",
        {"$s": slip_id})
    return (data.get("p") or [None])[0]


def shortest_path(user_id: str, target_id: str, depth: int = 6) -> list:
    data = _query(
        "query q($a: string, $b: string) { A as var(func: eq(user_id, $a)) B as var(func: eq(user_id, $b)) "
        f"path as shortest(from: uid(A), to: uid(B), depth: {int(depth)}) {{ follows }} "
        "chain(func: uid(path)) { uid user_id username } }", {"$a": user_id, "$b": target_id})
    names = {n["uid"]: n for n in data.get("chain", [])}
    paths = data.get("_path_") or []
    if not paths:
        return []
    ordered, node = [], paths[0]
    while node:
        ordered.append(names.get(node["uid"], {"uid": node["uid"]}))
        nxt = node.get("follows")
        node = nxt[0] if isinstance(nxt, list) else nxt
    return [{"user_id": n.get("user_id"), "username": n.get("username")} for n in ordered]
