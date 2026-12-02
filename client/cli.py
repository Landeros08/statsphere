import argparse
import json
import sys

import requests

from statsphere.config import PROJECT_ROOT, settings

BASE_URL = f"http://{settings.api_host}:{settings.api_port}"
SESSION_FILE = PROJECT_ROOT / ".statsphere_session.json"


class CliError(Exception):
    pass


def call(method: str, path: str, body: dict = None, params: dict = None, timeout: int = 300):
    try:
        response = requests.request(method, BASE_URL + path, json=body,
                                    params={k: v for k, v in (params or {}).items() if v is not None}, timeout=timeout)
    except requests.ConnectionError:
        raise CliError(f"The API is not running at {BASE_URL}. Start it with: python -m statsphere.api")
    data = response.json() if response.content else None
    if response.status_code >= 400:
        raise CliError(f"{response.status_code} {(data or {}).get('description') or (data or {}).get('title')}")
    return data


def session() -> dict:
    if not SESSION_FILE.exists():
        raise CliError("You are not logged in. Run: python -m client.cli login <username>")
    return json.loads(SESSION_FILE.read_text(encoding="utf-8"))


def me() -> str:
    return session()["user_id"]


def user_id_of(name: str) -> str:
    return name if name.startswith("u_") else call("GET", "/users", params={"username": name})["_id"]


def table(rows: list, columns: list, headers: list = None) -> None:
    if not rows:
        print("(no results)")
        return
    headers = headers or columns
    text = [[("" if r.get(c) is None else (f"{r.get(c):.2f}" if isinstance(r.get(c), float) else str(r.get(c))))
             for c in columns] for r in rows]
    widths = [max(len(h), *(len(t[i]) for t in text)) for i, h in enumerate(headers)]
    print("  ".join(h.ljust(w) for h, w in zip(headers, widths)))
    print("  ".join("-" * w for w in widths))
    for t in text:
        print("  ".join(v.ljust(w) for v, w in zip(t, widths)))


def show(data) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def cmd_register(a):
    user = call("POST", "/users", {"username": a.username, "email": a.email, "country": a.country,
                                   "display_name": a.name})
    SESSION_FILE.write_text(json.dumps({"user_id": user["_id"], "username": user["username"]}), encoding="utf-8")
    print(f"Registered {user['username']} ({user['_id']}) with {user['balance']:.2f} credits. You are logged in.")


def cmd_login(a):
    user = call("POST", "/sessions", {"username": a.username, "device": "cli"})
    SESSION_FILE.write_text(json.dumps({"user_id": user["_id"], "username": user["username"]}), encoding="utf-8")
    print(f"Logged in as {user['username']}. Balance {user['balance']:.2f}")


def cmd_logout(a):
    SESSION_FILE.unlink(missing_ok=True)
    print("Logged out")


def cmd_whoami(a):
    u = call("GET", f"/users/{me()}")
    print(f"{u['username']} ({u['_id']})  {u.get('display_name', '')}  {u['country']}  status {u['status']}")
    print(f"Balance {u['balance']:.2f}  slips {u['stats']['slips_placed']}  won {u['stats']['slips_won']}  "
          f"followers {u['stats']['followers_count']}  following {u['stats']['following_count']}")
    print("Favorite teams: " + ", ".join(t["name"] for t in u["preferences"]["favorite_teams"]))
    if u.get("bio"):
        print(f"Bio: {u['bio']}")


def cmd_profile(a):
    body = {k: v for k, v in (("display_name", a.name), ("bio", a.bio), ("avatar_url", a.avatar)) if v is not None}
    call("PATCH", f"/users/{me()}", body)
    cmd_whoami(a)


def cmd_prefs(a):
    body = {}
    if a.teams is not None:
        body["favorite_teams"] = a.teams
    if a.odds:
        body["odds_format"] = a.odds
    if a.lang:
        body["language"] = a.lang
    show(call("PUT", f"/users/{me()}/preferences", body))


def cmd_activity(a):
    table(call("GET", f"/users/{me()}/activity", params={"date": a.date}),
          ["activity_ts", "activity_type", "entity_type", "entity_id"])


def cmd_deactivate(a):
    show(call("DELETE", f"/users/{me()}"))
    SESSION_FILE.unlink(missing_ok=True)


def cmd_competitions(a):
    table(call("GET", "/competitions"), ["_id", "name", "season_name", "matches_available"])


def cmd_matches(a):
    rows = call("GET", "/matches", params={"status": a.status})
    for r in rows:
        r["match"] = f"{r['home_team']['name']} vs {r['away_team']['name']}"
        fs = r.get("final_stats")
        r["score"] = f"{fs['home_score']}-{fs['away_score']}" if fs else ""
    table(rows, ["_id", "kickoff", "status", "match", "score"])


def cmd_match(a):
    m = call("GET", f"/matches/{a.match_id}", params={"user_id": me() if SESSION_FILE.exists() else None})
    print(f"{m['home_team']['name']} vs {m['away_team']['name']}  {m['status']}  kickoff {m['kickoff']}  at {m.get('venue')}")
    print(f"Original date {m['original_date']}  matchday {m.get('matchweek')}")
    for market in m["markets"]:
        print(f"  {market['k']:<7} " + "  ".join(f"{s['sel']} {s['odds']:.2f}" for s in market["selections"]))
    if m.get("final_stats"):
        fs = m["final_stats"]
        print(f"Final {fs['home_score']}-{fs['away_score']}  shots {fs['home']['shots']}-{fs['away']['shots']}  "
              f"xG {fs['home']['xg']}-{fs['away']['xg']}")


def cmd_team(a):
    t = call("GET", f"/teams/{a.team_id}")
    print(f"{t['name']} ({t['country']}), squad of {len(t['squad'])}")
    table(t["last_results"], ["kickoff", "opponent", "goals_for", "goals_against", "result"])


def cmd_player(a):
    p = call("GET", f"/players/{a.player_id}")
    print(f"{p['name']}, {p['position']}, {p['team_name']}, {p.get('nationality')}")
    table(p["season_stats"], ["season_id", "matches", "minutes", "goals", "assists", "shots", "xg", "passes", "yellow", "red"])


def cmd_search(a):
    r = call("GET", "/search", params={"q": a.text})
    table(r["teams"], ["_id", "name", "country"])
    table(r["players"], ["_id", "name", "team_name", "position"])


def cmd_replay(a):
    show(call("POST", f"/admin/matches/{a.match_id}/replay/{a.action}", {"speed": a.speed}))


def cmd_live(a):
    s = call("GET", f"/matches/{a.match_id}/live")
    print(f"{s['home_team']} {s['home_score']}-{s['away_score']} {s['away_team']}  minute {s['minute'] + 1}  {s['status']}")
    stats = call("GET", f"/matches/{a.match_id}/stats")
    names = ["shots", "shots_on_target", "passes", "fouls", "corners", "yellow_cards", "red_cards"]
    table([{"stat": n, "home": stats["home"].get(n, 0), "away": stats["away"].get(n, 0)} for n in names],
          ["stat", "home", "away"], ["stat", stats["home"]["team"], stats["away"]["team"]])


def cmd_events(a):
    if a.type:
        table(call("GET", f"/matches/{a.match_id}/events", params={"type": a.type}),
              ["minute", "player_name", "outcome", "xg"])
        return
    page = call("GET", f"/matches/{a.match_id}/events",
                params={"after_period": a.after_period, "after_index": a.after_index, "limit": a.limit})
    table(page["events"], ["period", "event_index", "minute", "event_type", "team_name", "player_name", "outcome"])
    if page["next"]:
        print(f"Next page: --after-period {page['next']['after_period']} --after-index {page['next']['after_index']}")


def cmd_shots(a):
    table(call("GET", f"/matches/{a.match_id}/shots"), ["minute", "player_name", "location_x", "location_y", "xg", "outcome"])


def cmd_odds(a):
    if a.history:
        table(call("GET", f"/matches/{a.match_id}/odds/{a.history}/history"),
              ["match_minute", "selection", "odds", "implied_prob", "is_simulated"])
    else:
        table(call("GET", f"/matches/{a.match_id}/odds"), ["market", "selection", "odds", "match_minute"])


def cmd_player_events(a):
    table(call("GET", f"/players/{a.player_id}/events", params={"limit": a.limit}),
          ["match_date", "opponent", "minute", "event_type", "outcome", "xg"])


def cmd_scoreboard(a):
    table(call("GET", "/scoreboard", params={"date": a.date}),
          ["kickoff", "home_team", "home_score", "away_score", "away_team", "minute", "status"])


def cmd_bet(a):
    selections = []
    for leg in a.legs:
        parts = leg.split(":")
        if len(parts) != 3:
            raise CliError("Each leg is MATCH_ID:MARKET:SELECTION, for example 3895302:1X2:HOME")
        selections.append({"match_id": parts[0], "market": parts[1], "selection": parts[2]})
    s = call("POST", "/betslips", {"user_id": me(), "stake": a.stake, "selections": selections, "device": "cli"})
    print(f"Slip {s['_id']} placed: {s['type']}, total odds {s['total_odds']}, stake {s['stake']:.2f}, "
          f"potential return {s['potential_return']:.2f}")


def cmd_slips(a):
    if a.active:
        table(call("GET", f"/users/{me()}/slips/active"), ["slip_id", "type", "legs", "stake", "total_odds", "placed_at"])
        return
    r = call("GET", f"/users/{me()}/slips", params={"status": a.status, "from": a.date_from, "to": a.date_to, "page": a.page})
    for s in r["slips"]:
        s["legs"] = len(s["selections"])
    table(r["slips"], ["_id", "placed_at", "type", "legs", "stake", "total_odds", "status", "payout"])
    print(f"Page {r['page']}")


def cmd_dashboard(a):
    d = call("GET", f"/users/{me()}/dashboard")
    o = d["overall"]
    print(f"{d['username']}  balance {d['balance']:.2f}  pending {d['pending']}")
    print(f"Settled {o.get('slips', 0)}  won {o.get('won', 0)}  win rate {o.get('win_rate', 0):.1%}  "
          f"profit {o.get('profit', 0):.2f}  ROI {o.get('roi', 0):.1%}")
    table(d["by_market"], ["market", "picks", "hits", "hit_rate"])


def cmd_leaderboard(a):
    table(call("GET", "/leaderboard"), ["username", "country", "slips", "roi"])


def cmd_exposure(a):
    table(call("GET", f"/admin/matches/{a.match_id}/exposure"),
          ["market", "selection", "slips", "total_stake", "max_liability"])


def cmd_match_feed(a):
    table(call("GET", f"/matches/{a.match_id}/predictions/feed"),
          ["placed_at", "username", "market", "selection", "odds", "stake"])


def cmd_follow(a):
    show(call("POST", f"/users/{me()}/follow/{user_id_of(a.user)}"))


def cmd_unfollow(a):
    show(call("DELETE", f"/users/{me()}/follow/{user_id_of(a.user)}"))


def cmd_network(a):
    n = call("GET", f"/users/{me()}/network")
    print(f"Following {n['following_count']}: " + ", ".join(x["username"] for x in n["following"]))
    print(f"Followers {n['followers_count']}: " + ", ".join(x["username"] for x in n["followers"]))


def cmd_suggestions(a):
    table(call("GET", f"/users/{me()}/suggestions"), ["username", "shared_teams", "mutual_follows"])


def cmd_feed(a):
    rows = call("GET", f"/users/{me()}/feed", params={"limit": a.limit})
    for r in rows:
        r["author"] = r["author"][0]["username"] if r.get("author") else ""
        r["picks"] = "; ".join(f"{s['home_team']}-{s['away_team']} {s['market']} {s['selection']}"
                               for s in r.get("selections", []))
    table(rows, ["placed_at", "author", "slip_id", "stake", "total_odds", "outcome", "likes", "picks"])


def cmd_picks(a):
    r = call("GET", f"/users/{me()}/network/picks", params={"match_id": a.match_id, "market": a.market})
    print(f"Picks of your network up to two hops for {a.match_id}, market {r['market']}:")
    table([{"selection": k, "users": v} for k, v in r["counts"].items()], ["selection", "users"])


def cmd_network_board(a):
    table(call("GET", f"/users/{me()}/network/leaderboard"), ["username", "won", "settled", "accuracy"])


def cmd_path(a):
    r = call("GET", f"/users/{me()}/path/{user_id_of(a.user)}")
    print(" -> ".join(x["username"] for x in r["path"]) if r["path"] else "No path within 6 hops")


def cmd_like(a):
    r = call("POST", f"/predictions/{a.slip_id}/likes", {"user_id": me()})
    print(f"Likes: {r['like_count']}")


def cmd_comment(a):
    show(call("POST", f"/predictions/{a.slip_id}/comments", {"user_id": me(), "text": a.text}))


def cmd_social(a):
    r = call("GET", f"/predictions/{a.slip_id}/social")
    print(f"Likes: {r['like_count']}")
    for c in r["comments"]:
        print(f"  {c['created_at']}  {c['author']['username']}: {c['text']}")


def cmd_ask(a):
    body = {"question": a.question, "match_id": a.match, "team_id": a.team, "player_id": a.player}
    if SESSION_FILE.exists():
        body["user_id"] = me()
    print("Thinking...")
    r = call("POST", "/ask", body)
    print(r["answer"])
    for s in r["sources"]:
        print(f"  [{s['number']}] {s['label']}  distance {s['distance']}")


def cmd_semantic(a):
    rows = call("GET", "/search/semantic", params={"q": a.text, "team_id": a.team, "from": a.date_from, "to": a.date_to})
    for r in rows:
        r["type"] = r["metadata"]["doc_type"]
        r["text"] = r["document"][:90] + "..."
    table(rows, ["distance", "type", "id", "text"])


def cmd_similar(a):
    table(call("GET", f"/matches/{a.match_id}/similar"), ["match_id", "match", "distance"])


def cmd_note(a):
    show(call("POST", "/admin/notes", {"team_id": a.team_id, "text": a.text, "kind": a.kind}))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m client.cli", description="StatSphere command line client")
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name, fn, help_text, *args):
        p = sub.add_parser(name, help=help_text)
        for arg in args:
            p.add_argument(*arg[0], **arg[1])
        p.set_defaults(fn=fn)
        return p

    add("register", cmd_register, "create an account and log in", (["username"], {}), (["email"], {}),
        (["--country"], {"default": "MX"}), (["--name"], {}))
    add("login", cmd_login, "log in with a username", (["username"], {}))
    add("logout", cmd_logout, "forget the current session")
    add("whoami", cmd_whoami, "show your profile")
    add("profile", cmd_profile, "edit your profile", (["--name"], {}), (["--bio"], {}), (["--avatar"], {}))
    add("prefs", cmd_prefs, "set your preferences", (["--teams"], {"nargs": "*"}),
        (["--odds"], {"choices": ["decimal", "american"]}), (["--lang"], {"choices": ["en", "es"]}))
    add("activity", cmd_activity, "your activity on a day", (["--date"], {}))
    add("deactivate", cmd_deactivate, "deactivate your account")
    add("competitions", cmd_competitions, "list competitions")
    add("matches", cmd_matches, "list matches", (["--status"], {"choices": ["scheduled", "live", "paused", "finished"]}))
    add("match", cmd_match, "match detail and odds", (["match_id"], {}))
    add("team", cmd_team, "team squad and last results", (["team_id"], {}))
    add("player", cmd_player, "player season totals", (["player_id"], {}))
    add("search", cmd_search, "search teams and players by name", (["text"], {}))
    add("replay", cmd_replay, "admin: control a replay", (["action"], {"choices": ["start", "pause", "resume", "stop", "speed"]}),
        (["match_id"], {}), (["--speed"], {"type": int, "default": 60}))
    add("live", cmd_live, "live score and team stats", (["match_id"], {}))
    add("events", cmd_events, "event timeline or events of one type", (["match_id"], {}),
        (["--type"], {"help": "shots, goals, cards, substitutions or a StatsBomb event type"}),
        (["--after-period"], {"type": int, "default": 0}), (["--after-index"], {"type": int, "default": -1}),
        (["--limit"], {"type": int, "default": 30}))
    add("shots", cmd_shots, "shot map of a match", (["match_id"], {}))
    add("odds", cmd_odds, "current odds or the history of a market", (["match_id"], {}),
        (["--history"], {"choices": ["1X2", "OU_2_5", "BTTS"]}))
    add("player-events", cmd_player_events, "events of a player in the season", (["player_id"], {}),
        (["--limit"], {"type": int, "default": 30}))
    add("scoreboard", cmd_scoreboard, "matches of a day", (["--date"], {}))
    add("bet", cmd_bet, "place a slip: bet --stake 20 MATCH:MARKET:SELECTION ...", (["legs"], {"nargs": "+"}),
        (["--stake"], {"type": float, "required": True}))
    add("slips", cmd_slips, "your slips", (["--active"], {"action": "store_true"}),
        (["--status"], {"choices": ["pending", "won", "lost"]}), (["--from"], {"dest": "date_from"}),
        (["--to"], {"dest": "date_to"}), (["--page"], {"type": int, "default": 1}))
    add("dashboard", cmd_dashboard, "your prediction dashboard")
    add("leaderboard", cmd_leaderboard, "global ROI leaderboard")
    add("exposure", cmd_exposure, "admin: stake per selection of a match", (["match_id"], {}))
    add("match-feed", cmd_match_feed, "latest predictions on a match", (["match_id"], {}))
    add("follow", cmd_follow, "follow a user", (["user"], {}))
    add("unfollow", cmd_unfollow, "unfollow a user", (["user"], {}))
    add("network", cmd_network, "your followers and following")
    add("suggestions", cmd_suggestions, "users to follow")
    add("feed", cmd_feed, "predictions of the users you follow", (["--limit"], {"type": int, "default": 10}))
    add("picks", cmd_picks, "what your network picked for a match", (["match_id"], {}), (["--market"], {"default": "1X2"}))
    add("network-board", cmd_network_board, "accuracy ranking of the users you follow")
    add("path", cmd_path, "shortest chain of follows to a user", (["user"], {}))
    add("like", cmd_like, "like a prediction", (["slip_id"], {}))
    add("comment", cmd_comment, "comment on a prediction", (["slip_id"], {}), (["text"], {}))
    add("social", cmd_social, "likes and comments of a prediction", (["slip_id"], {}))
    add("ask", cmd_ask, "ask the AI analyst", (["question"], {}), (["--match"], {}), (["--team"], {}), (["--player"], {}))
    add("semantic", cmd_semantic, "search reports and notes by meaning", (["text"], {}), (["--team"], {}),
        (["--from"], {"dest": "date_from"}), (["--to"], {"dest": "date_to"}))
    add("similar", cmd_similar, "matches similar to a match", (["match_id"], {}))
    add("note", cmd_note, "admin: add an analyst note", (["team_id"], {}), (["text"], {}),
        (["--kind"], {"default": "news", "choices": ["injury", "news", "tactics", "form"]}))
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        args.fn(args)
        return 0
    except CliError as error:
        print(f"Error: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
