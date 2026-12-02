from statsphere.api.endpoint import endpoint, param
from statsphere.services import catalog

ROUTES = [
    ("/competitions", endpoint(get=lambda req, body: catalog.competitions())),
    ("/matches", endpoint(get=lambda req, body: catalog.matches(
        param(req, "competition_id"), param(req, "season_id"), param(req, "status")))),
    ("/matches/{match_id}", endpoint(get=lambda req, body, match_id: catalog.match_detail(
        match_id, param(req, "user_id"), param(req, "device", "cli")))),
    ("/teams/{team_id}", endpoint(get=lambda req, body, team_id: catalog.team_page(team_id))),
    ("/players/{player_id}", endpoint(get=lambda req, body, player_id: catalog.player_page(player_id))),
    ("/search", endpoint(get=lambda req, body: catalog.search(param(req, "q", "")))),
]
