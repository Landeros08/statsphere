import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

load_dotenv(PROJECT_ROOT / ".env")


def _require(name: str) -> str:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        raise RuntimeError(f"Missing environment variable {name}. Copy .env.example to .env and fill it in.")
    return value.strip()


@dataclass(frozen=True)
class Settings:
    cassandra_hosts: list
    cassandra_port: int
    cassandra_dc: str
    cassandra_keyspace: str
    mongo_uri: str
    mongo_db: str
    dgraph_host: str
    chroma_host: str
    chroma_port: int
    embedding_model: str
    llm_base_url: str
    llm_model: str
    rag_max_distance: float
    statsbomb_competition_id: str
    statsbomb_season_id: str
    api_host: str
    api_port: int


def load_settings() -> Settings:
    return Settings(
        cassandra_hosts=[h.strip() for h in _require("CASSANDRA_HOSTS").split(",") if h.strip()],
        cassandra_port=int(_require("CASSANDRA_PORT")),
        cassandra_dc=_require("CASSANDRA_DC"),
        cassandra_keyspace=_require("CASSANDRA_KEYSPACE"),
        mongo_uri=_require("MONGO_URI"),
        mongo_db=_require("MONGO_DB"),
        dgraph_host=_require("DGRAPH_HOST"),
        chroma_host=_require("CHROMA_HOST"),
        chroma_port=int(_require("CHROMA_PORT")),
        embedding_model=_require("EMBEDDING_MODEL"),
        llm_base_url=_require("LLM_BASE_URL").rstrip("/"),
        llm_model=_require("LLM_MODEL"),
        rag_max_distance=float(_require("RAG_MAX_DISTANCE")),
        statsbomb_competition_id=_require("STATSBOMB_COMPETITION_ID"),
        statsbomb_season_id=_require("STATSBOMB_SEASON_ID"),
        api_host=_require("API_HOST"),
        api_port=int(_require("API_PORT")),
    )


settings = load_settings()
