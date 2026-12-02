import uuid

NAMESPACE = uuid.UUID("6f1c2d4e-8a3b-4c5d-9e7f-102938475665")


def _short(*parts) -> str:
    return uuid.uuid5(NAMESPACE, "|".join(str(p) for p in parts)).hex[:12]


def user_id(username: str) -> str:
    return f"u_{_short('user', username)}"


def slip_id(*parts) -> str:
    return f"b_{_short('slip', *parts)}"


def comment_id(*parts) -> str:
    return f"c_{_short('comment', *parts)}"


def note_id(*parts) -> str:
    return f"n_{_short('note', *parts)}"


def new_user_id() -> str:
    return f"u_{uuid.uuid4().hex[:12]}"


def new_slip_id() -> str:
    return f"b_{uuid.uuid4().hex[:12]}"


def new_comment_id() -> str:
    return f"c_{uuid.uuid4().hex[:12]}"


def new_note_id() -> str:
    return f"n_{uuid.uuid4().hex[:12]}"
