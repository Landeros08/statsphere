from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2

from statsphere.config import settings
from statsphere.connections import chroma_conn

COLLECTIONS = {
    "match_reports": "Generated match report chunks: summary, halves, key events and stats",
    "player_profiles": "One profile per player and season",
    "analyst_notes": "Notes about injuries, news and tactics written by admins",
}

_embedding_function = None


def embedding_function():
    global _embedding_function
    if _embedding_function is None:
        _embedding_function = ONNXMiniLM_L6_V2()
    return _embedding_function


def get_collection(name: str):
    return chroma_conn.get_client().get_collection(name=name, embedding_function=embedding_function())


def create() -> None:
    client = chroma_conn.get_client()
    for name, description in COLLECTIONS.items():
        client.get_or_create_collection(
            name=name,
            embedding_function=embedding_function(),
            configuration={"hnsw": {"space": "cosine"}},
            metadata={"description": description, "embedding_model": settings.embedding_model},
        )


def drop() -> None:
    client = chroma_conn.get_client()
    existing = {c.name for c in client.list_collections()}
    for name in COLLECTIONS:
        if name in existing:
            client.delete_collection(name)


def describe() -> list:
    client = chroma_conn.get_client()
    existing = {c.name for c in client.list_collections()}
    report = []
    for name in COLLECTIONS:
        if name not in existing:
            report.append((name, False, "-", 0))
            continue
        collection = client.get_collection(name)
        hnsw = (collection.configuration or {}).get("hnsw") or {}
        report.append((name, True, hnsw.get("space", "l2"), collection.count()))
    return report
