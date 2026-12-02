from pymongo import MongoClient
from pymongo.database import Database

from statsphere.config import settings

_client = None


def get_client() -> MongoClient:
    global _client
    if _client is None:
        _client = MongoClient(settings.mongo_uri, serverSelectionTimeoutMS=5000, tz_aware=True)
    return _client


def get_db() -> Database:
    return get_client()[settings.mongo_db]


def server_version() -> str:
    client = get_client()
    client.admin.command("ping")
    return client.server_info()["version"]


def close() -> None:
    global _client
    if _client is not None:
        _client.close()
    _client = None
