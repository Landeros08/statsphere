from statsphere.api.endpoint import endpoint, int_param, param
from statsphere.services import social

ROUTES = [
    ("/users/{user_id}/follow/{target_id}", endpoint(
        post=lambda req, body, user_id, target_id: social.follow(user_id, target_id),
        delete=lambda req, body, user_id, target_id: social.unfollow(user_id, target_id))),
    ("/users/{user_id}/network", endpoint(get=lambda req, body, user_id: social.network(user_id))),
    ("/users/{user_id}/suggestions", endpoint(get=lambda req, body, user_id: social.suggestions(user_id))),
    ("/users/{user_id}/feed", endpoint(get=lambda req, body, user_id: social.feed(user_id, int_param(req, "limit", 20)))),
    ("/users/{user_id}/network/picks", endpoint(get=lambda req, body, user_id: social.network_picks(
        user_id, param(req, "match_id", ""), param(req, "market", "1X2")))),
    ("/users/{user_id}/network/leaderboard", endpoint(
        get=lambda req, body, user_id: social.network_leaderboard(user_id))),
    ("/users/{user_id}/path/{target_id}", endpoint(
        get=lambda req, body, user_id, target_id: social.path(user_id, target_id))),
    ("/predictions/{slip_id}/likes", endpoint(
        post=(lambda req, body, slip_id: social.like(slip_id, body.get("user_id", "")), 201))),
    ("/predictions/{slip_id}/comments", endpoint(
        post=(lambda req, body, slip_id: social.comment(slip_id, body.get("user_id", ""), body.get("text", "")), 201))),
    ("/predictions/{slip_id}/social", endpoint(get=lambda req, body, slip_id: social.prediction_social(slip_id))),
]
