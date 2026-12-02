from datetime import datetime, timezone

from statsphere import ids
from statsphere.schema import chroma_collections
from statsphere.text_chunks import split_words

RAG_COLLECTIONS = ("match_reports", "player_profiles", "analyst_notes")


def _combine(conditions: list):
    conditions = [c for c in conditions if c]
    if not conditions:
        return None
    return conditions[0] if len(conditions) == 1 else {"$and": conditions}


def _date_int(value: str):
    return int(value.replace("-", "")) if value else None


def report_filter(team_id: str = None, competition_id: str = None, date_from: str = None, date_to: str = None,
                  match_id: str = None) -> dict:
    conditions = []
    if team_id:
        conditions.append({"$or": [{"home_team_id": team_id}, {"away_team_id": team_id}]})
    if competition_id:
        conditions.append({"competition_id": competition_id})
    if date_from:
        conditions.append({"match_date": {"$gte": _date_int(date_from)}})
    if date_to:
        conditions.append({"match_date": {"$lte": _date_int(date_to)}})
    if match_id:
        conditions.append({"match_id": match_id})
    return _combine(conditions)


def note_filter(team_id: str = None, date_from: str = None, date_to: str = None) -> dict:
    conditions = []
    if team_id:
        conditions.append({"team_id": team_id})
    if date_from:
        conditions.append({"match_date": {"$gte": _date_int(date_from)}})
    if date_to:
        conditions.append({"match_date": {"$lte": _date_int(date_to)}})
    return _combine(conditions)


def profile_filter(team_id: str = None, player_id: str = None) -> dict:
    return _combine([{"team_id": team_id} if team_id else None, {"player_id": player_id} if player_id else None])


def query(collection: str, text: str, n: int = 5, where: dict = None) -> list:
    col = chroma_collections.get_collection(collection)
    if col.count() == 0:
        return []
    result = col.query(query_texts=[text], n_results=min(n, col.count()), where=where,
                       include=["documents", "metadatas", "distances"])
    return [{"id": i, "collection": collection, "document": d, "metadata": m, "distance": round(float(dist), 4)}
            for i, d, m, dist in zip(result["ids"][0], result["documents"][0], result["metadatas"][0],
                                     result["distances"][0])]


def semantic_search(text: str, team_id: str = None, competition_id: str = None, date_from: str = None,
                    date_to: str = None, n: int = 5) -> list:
    hits = query("match_reports", text, n, report_filter(team_id, competition_id, date_from, date_to))
    if not competition_id:
        hits += query("analyst_notes", text, n, note_filter(team_id, date_from, date_to))
    return sorted(hits, key=lambda h: h["distance"])[:n]


def similar_matches(match_id: str, n: int = 5) -> list:
    col = chroma_collections.get_collection("match_reports")
    found = col.get(ids=[f"{match_id}:summary:0"], include=["embeddings"])
    if not found["ids"]:
        return []
    result = col.query(query_embeddings=found["embeddings"], n_results=n,
                       where={"$and": [{"chunk_type": "summary"}, {"match_id": {"$ne": match_id}}]},
                       include=["documents", "metadatas", "distances"])
    return [{"match_id": m["match_id"], "distance": round(float(dist), 4), "summary": d}
            for d, m, dist in zip(result["documents"][0], result["metadatas"][0], result["distances"][0])]


def add_note(text: str, team_id: str, kind: str = "news", author: str = "admin", match_date: str = None) -> dict:
    note_id = ids.new_note_id()
    now = datetime.now(timezone.utc).replace(microsecond=0)
    day = _date_int(match_date) if match_date else int(now.strftime("%Y%m%d"))
    chunks = split_words(text)
    chroma_collections.get_collection("analyst_notes").upsert(
        ids=[f"{note_id}:{i}" for i in range(len(chunks))],
        documents=chunks,
        metadatas=[{"doc_type": "analyst_note", "kind": kind, "team_id": team_id, "note_id": note_id,
                    "match_date": day, "created_at": now.isoformat(), "author": author, "source": note_id}
                   for _ in chunks])
    return {"note_id": note_id, "chunks": len(chunks), "created_at": now}
