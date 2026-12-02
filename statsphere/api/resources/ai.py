from statsphere.api.endpoint import endpoint, int_param, param
from statsphere.services import ai

ROUTES = [
    ("/ask", endpoint(post=lambda req, body: ai.ask(body))),
    ("/search/semantic", endpoint(get=lambda req, body: ai.search(
        param(req, "q", ""), param(req, "team_id"), param(req, "competition_id"), param(req, "from"),
        param(req, "to"), int_param(req, "n", 5)))),
    ("/matches/{match_id}/similar", endpoint(get=lambda req, body, match_id: ai.similar(match_id, int_param(req, "n", 5)))),
    ("/admin/notes", endpoint(post=(lambda req, body: ai.add_note(body), 201))),
]
