from pathlib import Path
import logging
import os
import secrets

from flask import Flask, g, render_template, request
from werkzeug.exceptions import HTTPException

from . import storage

ROOT = Path(__file__).resolve().parent.parent


def create_app(test_config=None):
    app = Flask(
        __name__, template_folder=str(ROOT / "templates"),
        static_folder=str(ROOT / "static"), instance_relative_config=True,
        instance_path=os.environ.get("STOCKDESK_INSTANCE_PATH"),
    )
    app.config.from_mapping(
        DATABASE=str(Path(app.instance_path) / "stockdesk.sqlite3"),
        SECRET_KEY=None,
        DEMO_REGISTRATION=False,
        SEED_SAMPLE=True,
        MAX_CRAWL_PAGES=10,
        MAX_CONTENT_LENGTH=16 * 1024,
        LOG_LEVEL="INFO",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    app.config.from_prefixed_env(prefix="STOCKDESK")
    if test_config:
        app.config.update(test_config)
    app.logger.setLevel(getattr(logging, str(app.config["LOG_LEVEL"]).upper(), logging.INFO))
    app.teardown_appcontext(storage.close_db)

    from .views import bp, csrf_token
    from .cli import register_commands
    app.register_blueprint(bp)
    app.jinja_env.globals["csrf_token"] = csrf_token
    register_commands(app)

    @app.before_request
    def begin_request():
        g.request_id = secrets.token_hex(6)

    @app.after_request
    def finish_request(response):
        response.headers["X-Request-ID"] = g.get("request_id", "")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "object-src 'none'; base-uri 'self'; frame-ancestors 'self'; form-action 'self'"
        )
        if response.mimetype in ("application/json", "text/html"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(HTTPException)
    def handle_http_error(error):
        if request.path.startswith(("/api/", "/receive_code", "/progress/")):
            response = error.get_response()
            response.set_data(app.json.dumps({"code": -1, "message": error.description}))
            response.mimetype = "application/json"
            return response
        return render_template("error.html", status=error.code), error.code

    with app.app_context():
        storage.initialize(app.config, ROOT)
        if not app.config["SECRET_KEY"]:
            db = storage.get_db()
            with db:
                db.execute("INSERT OR IGNORE INTO settings VALUES ('secret_key', ?)", (secrets.token_hex(32),))
                app.config["SECRET_KEY"] = db.execute(
                    "SELECT value FROM settings WHERE key='secret_key'"
                ).fetchone()[0]
    return app
