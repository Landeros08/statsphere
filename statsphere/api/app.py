import falcon
import falcon.asgi

from statsphere.api.endpoint import JSON, endpoint
from statsphere.api.resources import accounts, ai, catalog, live, predictions, social

MODULES = [accounts, catalog, live, predictions, social, ai]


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
    return app


app = create_app()
