from pathlib import Path

import falcon
import falcon.asgi

from statsphere.api.endpoint import JSON, endpoint
from statsphere.api.resources import accounts, ai, catalog, live, predictions, social

MODULES = [accounts, catalog, live, predictions, social, ai]
FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


def _index(req, body):
    return {"service": "StatSphere API", "status": "ok",
            "routes": sorted({path for module in MODULES for path, _ in module.ROUTES})}


def create_app() -> falcon.asgi.App:
    app = falcon.asgi.App(cors_enable=True)
    app.req_options.media_handlers[falcon.MEDIA_JSON] = JSON
    app.resp_options.media_handlers[falcon.MEDIA_JSON] = JSON
    app.req_options.strip_url_path_trailing_slash = True
    app.add_route("/", endpoint(get=_index))
    for module in MODULES:
        for path, resource in module.ROUTES:
            app.add_route(path, resource)
    if FRONTEND_DIR.is_dir():
        app.add_static_route("/ui", str(FRONTEND_DIR), fallback_filename="index.html")
    return app


app = create_app()
