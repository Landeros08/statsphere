from statsphere.config import settings
from statsphere.connections import llm_client, mongo_conn
from statsphere.queries import chroma_queries

NO_ANSWER = "I could not find information about that in the StatSphere data."
PER_COLLECTION = 5
MAX_CHUNKS = 6
SYSTEM_PROMPT = (
    "You are the StatSphere football analyst. Answer the question using only the numbered context passages. "
    "Cite the passages you use with their number in brackets, like [1]. If the passages do not contain the answer, "
    "say that the StatSphere data does not cover it. Keep the answer under 150 words and answer in English."
)


def _match_label(match_id: str, cache: dict) -> str:
    if match_id not in cache:
        m = mongo_conn.get_db().matches.find_one({"_id": match_id}, {"home_team": 1, "away_team": 1, "original_date": 1})
        cache[match_id] = (f"{m['home_team']['name']} vs {m['away_team']['name']}, {m['original_date']:%d %b %Y}"
                           if m else f"match {match_id}")
    return cache[match_id]


def source_label(hit: dict, cache: dict) -> str:
    meta = hit["metadata"]
    if meta["doc_type"] == "match_report":
        return f"Match report: {_match_label(meta['match_id'], cache)} ({meta['chunk_type']})"
    if meta["doc_type"] == "player_profile":
        player = mongo_conn.get_db().players.find_one({"_id": meta["player_id"]}, {"name": 1})
        return f"Player profile: {player['name'] if player else meta['player_id']}"
    return f"Analyst note {meta['note_id']} ({meta.get('kind', 'note')})"


def retrieve(question: str, match_id: str = None, team_id: str = None, player_id: str = None) -> list:
    hits = []
    hits += chroma_queries.query("match_reports", question, PER_COLLECTION,
                                 chroma_queries.report_filter(team_id=team_id, match_id=match_id))
    hits += chroma_queries.query("player_profiles", question, PER_COLLECTION,
                                 chroma_queries.profile_filter(team_id, player_id))
    if not match_id and not player_id:
        hits += chroma_queries.query("analyst_notes", question, PER_COLLECTION, chroma_queries.note_filter(team_id))
    return sorted(hits, key=lambda h: h["distance"])


def build_prompt(question: str, chunks: list, labels: list) -> str:
    context = "\n\n".join(f"[{i + 1}] {label}\n{c['document']}" for i, (c, label) in enumerate(zip(chunks, labels)))
    return f"Context passages:\n\n{context}\n\nQuestion: {question}"


def ask(question: str, match_id: str = None, team_id: str = None, player_id: str = None,
        max_distance: float = None) -> dict:
    limit = settings.rag_max_distance if max_distance is None else max_distance
    hits = retrieve(question, match_id, team_id, player_id)
    relevant = [h for h in hits if h["distance"] <= limit][:MAX_CHUNKS]
    if not relevant:
        return {"question": question, "answer": NO_ANSWER, "sources": [], "used_llm": False,
                "closest_distance": hits[0]["distance"] if hits else None, "max_distance": limit}
    cache = {}
    labels = [source_label(h, cache) for h in relevant]
    answer = llm_client.chat(SYSTEM_PROMPT, build_prompt(question, relevant, labels))
    sources = [{"number": i + 1, "id": h["id"], "collection": h["collection"], "label": label,
                "distance": h["distance"]} for i, (h, label) in enumerate(zip(relevant, labels))]
    return {"question": question, "answer": answer, "sources": sources, "used_llm": True,
            "closest_distance": relevant[0]["distance"], "max_distance": limit}
