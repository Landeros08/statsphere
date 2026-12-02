from datetime import datetime, timezone

from statsphere.connections import mongo_conn

HANDLERS = {}


def handler(operation: str):
    def register(fn):
        HANDLERS[operation] = fn
        return fn
    return register


def enqueue(target: str, operation: str, entity_id: str, payload: dict = None, error: str = "") -> None:
    mongo_conn.get_db().sync_outbox.insert_one({
        "target": target,
        "operation": operation,
        "entity_id": entity_id,
        "payload": payload or {},
        "status": "pending",
        "attempts": 0,
        "last_error": error[:300],
        "created_at": datetime.now(timezone.utc),
        "completed_at": None,
    })


def run_or_enqueue(target: str, operation: str, entity_id: str, payload: dict = None) -> bool:
    try:
        HANDLERS[operation](entity_id, payload or {})
        return True
    except Exception as error:
        enqueue(target, operation, entity_id, payload, f"{type(error).__name__}: {error}")
        return False


def process_pending(limit: int = 50, max_attempts: int = 10) -> dict:
    db = mongo_conn.get_db()
    done = failed = 0
    for item in db.sync_outbox.find({"status": "pending"}).sort("created_at", 1).limit(limit):
        fn = HANDLERS.get(item["operation"])
        try:
            if fn is None:
                raise RuntimeError(f"No handler for {item['operation']}")
            fn(item["entity_id"], item.get("payload") or {})
            db.sync_outbox.update_one({"_id": item["_id"]}, {"$set": {"status": "done",
                                                                     "completed_at": datetime.now(timezone.utc)}})
            done += 1
        except Exception as error:
            attempts = item["attempts"] + 1
            db.sync_outbox.update_one({"_id": item["_id"]}, {"$set": {
                "attempts": attempts,
                "status": "failed" if attempts >= max_attempts else "pending",
                "last_error": f"{type(error).__name__}: {error}"[:300]}})
            failed += 1
    return {"done": done, "failed": failed}
