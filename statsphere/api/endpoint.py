import asyncio
import json
import uuid
from datetime import date, datetime
from decimal import Decimal
from functools import partial

import falcon
from bson.decimal128 import Decimal128
from bson.objectid import ObjectId
from falcon import media

from statsphere.services.errors import ServiceError


def _default(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal128):
        return float(value.to_decimal())
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (uuid.UUID, ObjectId)):
        return str(value)
    raise TypeError(f"Cannot serialize {type(value).__name__}")


JSON = media.JSONHandler(dumps=partial(json.dumps, default=_default, ensure_ascii=False), loads=json.loads)


def endpoint(**handlers):
    attrs = {}
    for method, spec in handlers.items():
        fn, status = spec if isinstance(spec, tuple) else (spec, 200)

        async def responder(self, req, resp, _fn=fn, _status=status, **params):
            body = {}
            if req.method in ("POST", "PUT", "PATCH"):
                body = await req.get_media(default_when_empty={})
                if not isinstance(body, dict):
                    raise falcon.HTTPBadRequest(title="Bad Request", description="The body must be a JSON object")
            try:
                result = await asyncio.to_thread(_fn, req, body, **params)
            except ServiceError as error:
                raise falcon.HTTPError(falcon.code_to_http_status(error.status), title=type(error).__name__,
                                       description=error.message)
            resp.status = falcon.code_to_http_status(_status)
            resp.media = result

        attrs[f"on_{method}"] = responder
    return type("Endpoint", (), attrs)()


def param(req, name: str, default=None):
    value = req.get_param(name)
    return default if value is None or value == "" else value


def int_param(req, name: str, default: int) -> int:
    value = req.get_param(name)
    if value is None or value == "":
        return default
    try:
        return int(value)
    except ValueError:
        raise falcon.HTTPBadRequest(title="Bad Request", description=f"{name} must be an integer")
