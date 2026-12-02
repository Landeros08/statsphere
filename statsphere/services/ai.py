from datetime import date

from statsphere.queries import chroma_queries, mongo_queries, rag
from statsphere.services import accounts
from statsphere.services.errors import BadRequest, NotFound

NOTE_KINDS = ("injury", "news", "tactics", "form")


def _check_date(value: str, name: str) -> None:
    if value:
        try:
            date.fromisoformat(value)
        except ValueError:
            raise BadRequest(f"{name} must be YYYY-MM-DD")


def ask(data: dict) -> dict:
    question = (data.get("question") or "").strip()
    if len(question) < 3:
        raise BadRequest("question is required")
    for key, finder in (("match_id", mongo_queries.match_by_id), ("team_id", mongo_queries.team_by_id),
                        ("player_id", mongo_queries.player_by_id)):
        if data.get(key) and finder(data[key]) is None:
            raise NotFound(f"Unknown {key} {data[key]}")
    result = rag.ask(question, data.get("match_id"), data.get("team_id"), data.get("player_id"))
    if data.get("user_id"):
        accounts.require_user(data["user_id"])
        accounts.log(data["user_id"], "ASK_AI", "question", "rag", data.get("device", "cli"),
                     {"question": question[:200], "chunks": ",".join(s["id"] for s in result["sources"])})
    return result


def search(q: str, team_id: str = None, competition_id: str = None, date_from: str = None, date_to: str = None,
           n: int = 5) -> list:
    if not q or len(q.strip()) < 3:
        raise BadRequest("q is required")
    _check_date(date_from, "from")
    _check_date(date_to, "to")
    return chroma_queries.semantic_search(q, team_id, competition_id, date_from, date_to, max(1, min(int(n), 20)))


def similar(match_id: str, n: int = 5) -> list:
    if mongo_queries.match_by_id(match_id) is None:
        raise NotFound(f"Match {match_id} does not exist")
    results = chroma_queries.similar_matches(match_id, max(1, min(int(n), 10)))
    if not results:
        raise BadRequest(f"Match {match_id} has no report yet, it must be finished first")
    for r in results:
        m = mongo_queries.match_by_id(r["match_id"])
        r["match"] = f"{m['home_team']['name']} vs {m['away_team']['name']}" if m else r["match_id"]
    return results


def add_note(data: dict) -> dict:
    text = (data.get("text") or "").strip()
    team_id = str(data.get("team_id") or "")
    kind = data.get("kind") or "news"
    if len(text.split()) < 5:
        raise BadRequest("A note needs at least 5 words")
    if mongo_queries.team_by_id(team_id) is None:
        raise NotFound(f"Team {team_id} does not exist")
    if kind not in NOTE_KINDS:
        raise BadRequest(f"kind must be one of {', '.join(NOTE_KINDS)}")
    _check_date(data.get("match_date"), "match_date")
    return chroma_queries.add_note(text, team_id, kind, data.get("author") or "admin", data.get("match_date"))
