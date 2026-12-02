import json

import pydgraph

from statsphere.config import settings

_stub = None
_client = None


def get_client() -> pydgraph.DgraphClient:
    global _stub, _client
    if _client is None:
        _stub = pydgraph.DgraphClientStub(settings.dgraph_host)
        _client = pydgraph.DgraphClient(_stub)
    return _client


def query(dql: str, variables: dict = None) -> dict:
    txn = get_client().txn(read_only=True)
    try:
        response = txn.query(dql, variables=variables) if variables else txn.query(dql)
        return json.loads(response.json)
    finally:
        txn.discard()


def server_version() -> str:
    return str(get_client().check_version())


def close() -> None:
    global _stub, _client
    if _stub is not None:
        _stub.close()
    _stub = None
    _client = None
