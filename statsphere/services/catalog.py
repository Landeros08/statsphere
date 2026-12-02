from statsphere.config import settings
from statsphere.queries import mongo_queries
from statsphere.services import accounts
from statsphere.services.errors import BadRequest, NotFound


def competitions() -> list:
    return mongo_queries.competitions()


def matches(competition_id: str = None, season_id: str = None, status: str = None) -> list:
    if status and status not in ("scheduled", "live", "paused", "finished"):
        raise BadRequest("status must be scheduled, live, paused or finished")
    return mongo_queries.matches_by_competition(competition_id or settings.statsbomb_competition_id,
                                                season_id or settings.statsbomb_season_id, status)


def match_detail(match_id: str, user_id: str = None, device: str = "cli") -> dict:
    match = mongo_queries.match_by_id(match_id)
    if match is None:
        raise NotFound(f"Match {match_id} does not exist")
    if user_id:
        accounts.require_user(user_id)
        accounts.log(user_id, "VIEW_MATCH", "match", match_id, device)
    return match


def team_page(team_id: str) -> dict:
    team = mongo_queries.team_by_id(team_id)
    if team is None:
        raise NotFound(f"Team {team_id} does not exist")
    team["last_results"] = mongo_queries.team_form(team_id)
    return team


def player_page(player_id: str) -> dict:
    player = mongo_queries.player_by_id(player_id)
    if player is None:
        raise NotFound(f"Player {player_id} does not exist")
    return player


def search(q: str) -> dict:
    if not q or len(q.strip()) < 2:
        raise BadRequest("Search needs at least 2 characters")
    return mongo_queries.search_names(q)
