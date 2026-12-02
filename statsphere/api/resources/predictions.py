from statsphere.api.endpoint import endpoint, int_param, param
from statsphere.services import predictions

ROUTES = [
    ("/betslips", endpoint(post=(lambda req, body: predictions.place_slip(body), 201))),
    ("/users/{user_id}/slips/active", endpoint(get=lambda req, body, user_id: predictions.active_slips(user_id))),
    ("/users/{user_id}/slips", endpoint(get=lambda req, body, user_id: predictions.history(
        user_id, param(req, "status"), param(req, "from"), param(req, "to"), int_param(req, "page", 1)))),
    ("/users/{user_id}/dashboard", endpoint(get=lambda req, body, user_id: predictions.dashboard(user_id))),
    ("/matches/{match_id}/predictions/feed", endpoint(
        get=lambda req, body, match_id: predictions.prediction_feed(match_id, int_param(req, "limit", 20)))),
    ("/leaderboard", endpoint(get=lambda req, body: predictions.leaderboard())),
    ("/admin/matches/{match_id}/exposure", endpoint(get=lambda req, body, match_id: predictions.exposure(match_id))),
]
