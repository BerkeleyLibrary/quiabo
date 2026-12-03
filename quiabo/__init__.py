"""Flask application intialization functions."""

from flask import Flask
from flask.logging import default_handler

from quiabo import health, jobs, languages, root
from quiabo.cache import cache
from quiabo.celery import celery_init_app
from quiabo.logging import JsonFormatter


def create_app() -> Flask:
    """
    Creates the Flask application.

    :rtype: Flask
    """
    flask_app = Flask(__name__)

    default_handler.setFormatter(JsonFormatter())

    flask_app.config.update(
        OCR_MAX_RETRIES=3,
        OCR_RETRY_BACKOFF=30,
        OCR_THROUGHPUT_BYTES_PER_SECOND=500_000,
    )

    flask_app.config.from_prefixed_env(prefix="QUIABO")
    cache.init_app(flask_app)

    flask_app.register_blueprint(root.bp)
    flask_app.register_blueprint(health.bp)
    flask_app.register_blueprint(jobs.bp)
    flask_app.register_blueprint(languages.bp)

    return flask_app


app = create_app()
celery_app = celery_init_app(app)
