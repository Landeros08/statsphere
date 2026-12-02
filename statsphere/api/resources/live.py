from statsphere.api.endpoint import endpoint, int_param, param
from statsphere.services import live


def _events(req, match_id):
    kind = param(req, "type")
    if kind:
        return live.events_of_type(match_id, kind)
    return live.timeline(match_id, int_param(req, "after_period", 0), int_param(req, "after_index", -1),
                         int_param(req, "limit", 50))


ROUTES = [
    ("/admin/matches/{match_id}/replay/{action}", endpoint(
        post=lambda req, body, match_id, action: live.replay(match_id, action, body.get("speed")))),
    ("/matches/{match_id}/live", endpoint(get=lambda req, body, match_id: live.live_state(match_id))),
    ("/matches/{match_id}/events", endpoint(get=lambda req, body, match_id: _events(req, match_id))),
    ("/matches/{match_id}/stats", endpoint(get=lambda req, body, match_id: live.team_stats(match_id))),
    ("/matches/{match_id}/shots", endpoint(get=lambda req, body, match_id: live.shot_map(match_id))),
    ("/matches/{match_id}/odds", endpoint(get=lambda req, body, match_id: live.odds(match_id))),
    ("/matches/{match_id}/odds/{market}/history", endpoint(
        get=lambda req, body, match_id, market: live.odds_history(match_id, market))),
    ("/players/{player_id}/events", endpoint(get=lambda req, body, player_id: live.player_events(
        player_id, param(req, "season_id"), int_param(req, "limit", 100)))),
    ("/scoreboard", endpoint(get=lambda req, body: live.scoreboard(param(req, "date")))),
]
