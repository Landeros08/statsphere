from datetime import timedelta

from statsphere import ids
from statsphere.config import settings
from statsphere.schema import chroma_collections
from statsphere.text_chunks import split_words

INJURIES = ["hamstring", "calf", "ankle", "knee", "groin", "back"]
FOCUS_TEAM_ID = "904"


def _n(count: int, singular: str, plural: str = None) -> str:
    return f"{count} {singular if count == 1 else plural or singular + 's'}"


def upsert(collection_name: str, records: list, batch_size: int = 64) -> int:
    collection = chroma_collections.get_collection(collection_name)
    for start in range(0, len(records), batch_size):
        part = records[start:start + batch_size]
        collection.upsert(ids=[r[0] for r in part], documents=[r[1] for r in part], metadatas=[r[2] for r in part])
    return len(records)


def player_record(p: dict):
    stats = [s for s in p.get("season_stats") or [] if s["season_id"] == settings.statsbomb_season_id]
    if not stats or stats[0]["minutes"] == 0:
        return None
    s = stats[0]
    scope = ("the Bundesliga 2023/24 matches of Bayer Leverkusen loaded in StatSphere"
             if p["team_id"] == FOCUS_TEAM_ID else "the Bundesliga 2023/24 matches against Bayer Leverkusen")
    text = (f"{p['name']}, {p['position'].lower()} for {p['team_name']}"
            + (f", nationality {p['nationality']}" if p.get("nationality") else "")
            + f". In {scope}, he played {_n(s['matches'], 'match', 'matches')} and {s['minutes']} minutes. "
            f"He scored {_n(s['goals'], 'goal')} and gave {_n(s['assists'], 'assist')}, took "
            f"{_n(s['shots'], 'shot')} worth {s['xg']} expected goals, made {_n(s['passes'], 'pass', 'passes')} "
            f"and received {_n(s['yellow'], 'yellow card')} and {_n(s['red'], 'red card')}.")
    return (f"{p['_id']}:{settings.statsbomb_season_id}", text, {
        "doc_type": "player_profile", "player_id": p["_id"], "team_id": p["team_id"],
        "season_id": settings.statsbomb_season_id, "source": "generated"})


def player_records(catalog: dict) -> list:
    return [r for r in (player_record(p) for p in catalog["players"].values()) if r]


def _form_note(team_id: str, catalog: dict) -> str:
    team = catalog["teams"][team_id]["name"]
    finished = [m for m in catalog["matches"] if m["status"] == "finished" and team_id in m["team_ids"]]
    if not finished:
        return ""
    w = d = l = gf = ga = 0
    lines = []
    for m in finished:
        home = m["home_team"]["team_id"] == team_id
        hs, as_ = m["final_stats"]["home_score"], m["final_stats"]["away_score"]
        mine, theirs = (hs, as_) if home else (as_, hs)
        gf, ga = gf + mine, ga + theirs
        if mine > theirs:
            w += 1
        elif mine < theirs:
            l += 1
        else:
            d += 1
        opponent = m["away_team"]["name"] if home else m["home_team"]["name"]
        lines.append(f"{mine}-{theirs} {'at home' if home else 'away'} against {opponent}")
    if team_id == FOCUS_TEAM_ID:
        recent = "; ".join(lines[-5:])
        return (f"Form report for {team}. In the {len(finished)} league matches already played in StatSphere they "
                f"won {w}, drew {d} and lost {l}, scoring {gf} goals and conceding {ga}. Their last five results "
                f"were: {recent}.")
    return (f"Head to head note for {team} against Bayer Leverkusen this season: "
            + "; ".join(lines) + f". In total {team} scored {gf} and conceded {ga} in these matches.")


def note_records(rng, catalog: dict, now) -> list:
    notes = []
    for tid in sorted(catalog["teams"]):
        text = _form_note(tid, catalog)
        if text:
            notes.append(("form", tid, now.date(), text))
    scheduled = [m for m in catalog["matches"] if m["status"] == "scheduled"]
    for m in scheduled:
        for side in ("home_team", "away_team"):
            tid = m[side]["team_id"]
            squad = [p for p in catalog["players"].values() if p["team_id"] == tid and p["season_stats"]
                     and p["season_stats"][0]["minutes"] > 0]
            if not squad or rng.random() < 0.4:
                continue
            p = rng.choice(squad)
            other = m["away_team"]["name"] if side == "home_team" else m["home_team"]["name"]
            injury = rng.choice(INJURIES)
            notes.append(("injury", tid, m["kickoff"].date(),
                          f"Injury news for {m[side]['name']} before the match against {other}. {p['name']} "
                          f"trained apart from the group this week with a {injury} problem and is a doubt. "
                          f"If he cannot play, {m[side]['name']} lose a {p['position'].lower()} who has played "
                          f"{p['season_stats'][0]['minutes']} minutes in the matches loaded so far."))
        home, away = m["home_team"]["name"], m["away_team"]["name"]
        notes.append(("tactics", m["home_team"]["team_id"], m["kickoff"].date(),
                      f"Tactical preview of {home} vs {away}. Bayer Leverkusen usually play a back three with "
                      f"very high wing backs and keep most of the ball. Expect {away if m['home_team']['team_id'] == FOCUS_TEAM_ID else home} "
                      f"to defend deep and look for counter attacks, so the over and under market depends on "
                      f"whether Leverkusen score early."))
    records = []
    for n, (kind, tid, date, text) in enumerate(notes):
        nid = ids.note_id(kind, tid, n)
        created = now - timedelta(hours=rng.randint(1, 72))
        for i, chunk in enumerate(split_words(text)):
            records.append((f"{nid}:{i}", chunk, {
                "doc_type": "analyst_note", "kind": kind, "team_id": tid, "note_id": nid,
                "match_date": int(date.strftime("%Y%m%d")), "created_at": created.isoformat(),
                "author": "admin", "source": nid}))
    return records


def load(rng, catalog: dict, report_chunks: list, now) -> dict:
    return {
        "match_reports": upsert("match_reports", report_chunks),
        "player_profiles": upsert("player_profiles", player_records(catalog)),
        "analyst_notes": upsert("analyst_notes", note_records(rng, catalog, now)),
    }
