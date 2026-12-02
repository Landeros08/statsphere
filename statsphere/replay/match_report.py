from collections import defaultdict

from statsphere.replay.match_events import RED_CARDS, card, event_type, goal_team, team_id, xg


def _name(ev: dict, names: dict) -> str:
    if "player" not in ev:
        return "an unknown player"
    return names.get(str(ev["player"]["id"]), ev["player"]["name"])


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _result_sentence(home: str, away: str, hs: int, as_: int) -> str:
    if hs > as_:
        return f"{home} beat {away} {hs}-{as_}."
    if hs < as_:
        return f"{away} won {as_}-{hs} away at {home}."
    return f"{home} and {away} drew {hs}-{as_}."


def _goals(match: dict, events: list, names: dict) -> list:
    by_id = {ev["id"]: ev for ev in events}
    home = match["home_team"]["team_id"]
    score = {"home": 0, "away": 0}
    goals = []
    for ev in events:
        tid = goal_team(ev)
        if tid is None:
            continue
        side = "home" if tid == home else "away"
        score[side] += 1
        kind = event_type(ev)
        if kind == "Own Goal For":
            against = next((e for e in events if event_type(e) == "Own Goal Against" and e["minute"] == ev["minute"]),
                           None)
            scorer = f"an own goal by {_name(against, names)}" if against else "an own goal"
            detail, chance, assist = "", None, None
        else:
            scorer = _name(ev, names)
            shot = ev["shot"]
            detail = f"{shot.get('type', {}).get('name', 'open play').lower()} shot with the {shot.get('body_part', {}).get('name', 'foot').lower()}"
            chance = xg(ev)
            key = by_id.get(shot.get("key_pass_id"))
            assist = _name(key, names) if key else None
        team_name = match["home_team"]["name"] if side == "home" else match["away_team"]["name"]
        goals.append({"minute": ev["minute"] + 1, "period": ev["period"], "team": team_name, "scorer": scorer,
                      "detail": detail, "xg": chance, "assist": assist,
                      "score": f"{score['home']}-{score['away']}"})
    return goals


def _reds(match: dict, events: list, names: dict) -> list:
    out = []
    for ev in events:
        found = card(ev)
        if found in RED_CARDS:
            team_name = match["home_team"]["name"] if team_id(ev) == match["home_team"]["team_id"] else match["away_team"]["name"]
            out.append({"minute": ev["minute"] + 1, "player": _name(ev, names), "team": team_name, "card": found})
    return out


def _half_numbers(match: dict, events: list, period: int) -> dict:
    home = match["home_team"]["team_id"]
    numbers = {"home": defaultdict(float), "away": defaultdict(float)}
    best_miss = None
    for ev in events:
        if ev["period"] != period or event_type(ev) != "Shot":
            continue
        side = "home" if team_id(ev) == home else "away"
        numbers[side]["shots"] += 1
        numbers[side]["xg"] += xg(ev) or 0.0
        if ev["shot"]["outcome"]["name"] != "Goal" and (best_miss is None or (xg(ev) or 0) > (xg(best_miss) or 0)):
            best_miss = ev
    return {"numbers": numbers, "best_miss": best_miss}


def _metadata(match: dict, chunk_type: str) -> dict:
    original = match["original_date"]
    return {
        "doc_type": "match_report",
        "chunk_type": chunk_type,
        "match_id": match["_id"],
        "competition_id": match["competition"]["competition_id"],
        "season_id": match["competition"]["season_id"],
        "home_team_id": match["home_team"]["team_id"],
        "away_team_id": match["away_team"]["team_id"],
        "match_date": int(original.strftime("%Y%m%d")),
        "source": "generated",
    }


def build_chunks(match: dict, events: list, stats: dict, names: dict) -> list:
    home, away = match["home_team"]["name"], match["away_team"]["name"]
    hs, as_ = stats["home_score"], stats["away_score"]
    h, a = stats["home"], stats["away"]
    goals = _goals(match, events, names)
    reds = _reds(match, events, names)
    played = match["original_date"].strftime("%d %B %Y")
    venue = match.get("venue") or "the home stadium"
    chunks = []

    scorers = "; ".join(f"{g['scorer']} for {g['team']} in minute {g['minute']}" for g in goals) or "no goals were scored"
    summary = (
        f"{home} vs {away}, Bundesliga 2023/24 matchday {match.get('matchweek', '')}, played on {played} at {venue}. "
        f"{_result_sentence(home, away, hs, as_)} Goals: {scorers}. "
        f"{home} took {_plural(h['shots'], 'shot')} with {h['shots_on_target']} on target and {h['xg']} expected goals, "
        f"while {away} took {_plural(a['shots'], 'shot')} with {a['shots_on_target']} on target and {a['xg']} expected goals. "
        f"{home} completed {round(h['pass_share'] * 100)} percent of the passes in the match. "
        + (f"The match had {_plural(len(reds), 'red card')}. " if reds else "There were no red cards. ")
        + ("The result matched the chances created." if (hs - as_) * (h['xg'] - a['xg']) > 0 or (hs == as_ and abs(h['xg'] - a['xg']) < 0.5)
           else "The result went against the balance of chances measured by expected goals.")
    )
    chunks.append((f"{match['_id']}:summary:0", summary, _metadata(match, "summary")))

    for period, label in ((1, "First half"), (2, "Second half")):
        info = _half_numbers(match, events, period)
        n = info["numbers"]
        half_goals = [g for g in goals if g["period"] == period]
        score_end = half_goals[-1]["score"] if half_goals else (
            "0-0" if period == 1 else next((g["score"] for g in reversed(goals) if g["period"] == 1), "0-0"))
        text = (
            f"{label} of {home} vs {away}. {home} had {_plural(int(n['home']['shots']), 'shot')} worth "
            f"{round(n['home']['xg'], 2)} xG and {away} had {_plural(int(n['away']['shots']), 'shot')} worth "
            f"{round(n['away']['xg'], 2)} xG. "
        )
        if half_goals:
            text += "Goals in this half: " + "; ".join(
                f"minute {g['minute']}, {g['scorer']} for {g['team']}, making it {g['score']}" for g in half_goals) + ". "
        else:
            text += "Nobody scored in this half. "
        miss = info["best_miss"]
        if miss is not None:
            miss_team = home if team_id(miss) == match["home_team"]["team_id"] else away
            text += (f"The biggest missed chance was {_name(miss, names)} for {miss_team} in minute {miss['minute'] + 1}, "
                     f"a shot worth {round(xg(miss) or 0, 2)} xG that ended {miss['shot']['outcome']['name'].lower()}. ")
        text += f"The score at the end of the half was {score_end}."
        chunks.append((f"{match['_id']}:half{period}:0", text, _metadata(match, f"half{period}")))

    for i, g in enumerate(goals):
        text = f"Goal in {home} vs {away}. In minute {g['minute']} {g['scorer']} scored for {g['team']}"
        if g["detail"]:
            article = "an" if g["detail"][0] in "aeiou" else "a"
            text += f" with {article} {g['detail']}"
        if g["xg"] is not None:
            text += f", a chance worth {round(g['xg'], 2)} xG"
        if g["assist"]:
            text += f", from a pass by {g['assist']}"
        text += f". The score became {g['score']}."
        chunks.append((f"{match['_id']}:goal:{i}", text, _metadata(match, "goal")))

    for i, r in enumerate(reds):
        text = (f"Red card in {home} vs {away}. In minute {r['minute']} {r['player']} of {r['team']} was sent off "
                f"after a {r['card'].lower()}, leaving {r['team']} with ten players for the rest of the match.")
        chunks.append((f"{match['_id']}:red:{i}", text, _metadata(match, "red_card")))

    stats_text = (
        f"Match statistics for {home} {hs}-{as_} {away}. "
        f"Shots: {home} {h['shots']}, {away} {a['shots']}. Shots on target: {home} {h['shots_on_target']}, "
        f"{away} {a['shots_on_target']}. Expected goals: {home} {h['xg']}, {away} {a['xg']}. "
        f"Passes: {home} {h['passes']}, {away} {a['passes']}. Corners: {home} {h['corners']}, {away} {a['corners']}. "
        f"Fouls: {home} {h['fouls']}, {away} {a['fouls']}. Yellow cards: {home} {h['yellow_cards']}, "
        f"{away} {a['yellow_cards']}. Red cards: {home} {h['red_cards']}, {away} {a['red_cards']}."
    )
    chunks.append((f"{match['_id']}:stats:0", stats_text, _metadata(match, "stats")))
    return chunks
