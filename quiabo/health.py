"""Healthcheck endpoint for Quiabo and its dependencies."""

import subprocess

from flask import Blueprint, current_app
from pytesseract.pytesseract import tesseract_cmd
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError


bp = Blueprint("health", __name__, url_prefix="/health")

def _check_redis(url: str, name: str) -> dict[str, str | bool]:
    """Check connectivity to a Redis instance.

    :param url: The Redis connection URL.
    :type url: str
    :param name: The descriptive name of the Redis service.
    :type name: str
    :return: The Redis healthcheck result.
    :rtype: dict[str, str | bool]
    """
    try:
        with Redis.from_url(
            url,
            socket_connect_timeout=2,
            socket_timeout=2,
        ) as client:
            if client.ping():
                return {
                    "message": f"{name} is responding",
                    "success": True,
                }
    except RedisError:
        pass

    return {
        "message": f"{name} is not responding",
        "success": False,
    }


def check_redis_cache() -> dict[str, str | bool]:
    """Check connectivity to the configured Redis cache.

    :return: The Redis cache healthcheck result.
    :rtype: dict[str, str | bool]
    """
    return _check_redis(
        current_app.config["CACHE_REDIS_URL"],
        "Redis cache",
    )


def check_redis_broker() -> dict[str, str | bool]:
    """Check connectivity to the configured Redis broker.

    :return: The Redis broker healthcheck result.
    :rtype: dict[str, str | bool]
    """

    return _check_redis(
        current_app.config["CELERY"]["broker_url"],
        "Redis broker",
    )


def check_postgres() -> dict[str, str | bool]:
    """Check connectivity to the configured PostgreSQL backend.

    :return: The PostgreSQL healthcheck result.
    :rtype: dict[str, str | bool]
    """
    backend_url = current_app.config["CELERY"]["result_backend"]
    url = make_url(backend_url.removeprefix("db+"))
    url = url.set(drivername="postgresql+psycopg")

    try:
        engine = create_engine(
            url,
            connect_args={"connect_timeout": 2},
        )
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        finally:
            engine.dispose()
    except SQLAlchemyError:
        return {
            "message": "PostgreSQL is not responding",
            "success": False,
        }

    return {
        "message": "PostgreSQL is responding",
        "success": True,
    }


def check_tesseract() -> dict[str, str | bool]:
    """Check whether the Tesseract executable is available.

    :return: The Tesseract healthcheck result.
    :rtype: dict[str, str | bool]
    """
    try:
        subprocess.run(
            [tesseract_cmd, "--version"],
            capture_output=True,
            timeout=2,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return {
            "message": "Tesseract is not available",
            "success": False,
        }

    return {
        "message": "Tesseract is available",
        "success": True,
    }


@bp.route("")
def default() -> tuple[dict[str, dict[str, str | bool]], int]:
    """Check the health of the application and its dependencies.

    :return: Individual healthcheck results and an HTTP status code.
    :rtype: tuple[dict[str, dict[str, str | bool]], int]
    """
    results: dict[str, dict[str, str | bool]] = {
        "default": {"message": "Application is running", "success": True},
        "redis_cache": check_redis_cache(),
        "redis_broker": check_redis_broker(),
        "postgres": check_postgres(),
        "tesseract": check_tesseract(),
    }

    status = 200 if all(result["success"] for result in results.values()) else 503

    return results, status
