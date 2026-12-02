from statsphere.api.endpoint import endpoint, param
from statsphere.services import accounts

ROUTES = [
    ("/users", endpoint(post=(lambda req, body: accounts.register(body), 201),
                        get=lambda req, body: accounts.find_by_username(param(req, "username", "")))),
    ("/sessions", endpoint(post=lambda req, body: accounts.login(body))),
    ("/users/{user_id}", endpoint(
        get=lambda req, body, user_id: accounts.get_profile(user_id),
        patch=lambda req, body, user_id: accounts.update_profile(user_id, body),
        delete=lambda req, body, user_id: accounts.deactivate(user_id))),
    ("/users/{user_id}/preferences", endpoint(
        put=lambda req, body, user_id: accounts.set_preferences(user_id, body))),
    ("/users/{user_id}/activity", endpoint(
        get=lambda req, body, user_id: accounts.activity(user_id, param(req, "date")))),
]
