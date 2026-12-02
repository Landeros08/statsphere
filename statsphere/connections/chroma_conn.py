import chromadb
from chromadb.config import Settings as ChromaSettings

from statsphere.config import settings

_client = None


def get_client():
    global _client
    if _client is None:
        _client = chromadb.HttpClient(
            host=settings.chroma_host,
            port=settings.chroma_port,
            settings=ChromaSettings(anonymized_telemetry=False),
        )
    return _client


def server_version() -> str:
    client = get_client()
    client.heartbeat()
    return client.get_version()


def close() -> None:
    global _client
    _client = None
