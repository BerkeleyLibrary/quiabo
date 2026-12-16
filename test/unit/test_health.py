"""Test route/controller for healthchecks."""

import subprocess
from unittest.mock import patch

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.exc import OperationalError

from quiabo.health import (
    check_redis_cache,
    check_redis_broker,
    check_postgres,
    check_tesseract,
)


@pytest.mark.parametrize(
    "unhealthy_checks",
    [
        (),
        ("redis_cache",),
        ("redis_broker",),
        ("postgres",),
        ("tesseract",),
        ("redis_cache", "redis_broker"),
        ("redis_cache", "redis_broker", "postgres", "tesseract"),
    ],
)
def test_health_default_route(client, unhealthy_checks):
    """Test the healthcheck endpoint with healthy and unhealthy dependencies."""
    checks = (
        "redis_cache",
        "redis_broker",
        "postgres",
        "tesseract",
    )

    expected = {
        name: {
            "message": f"{name} healthcheck result",
            "success": name not in unhealthy_checks,
        }
        for name in checks
    }

    with (
        patch("quiabo.health.check_redis_cache") as mock_cache,
        patch("quiabo.health.check_redis_broker") as mock_broker,
        patch("quiabo.health.check_postgres") as mock_postgres,
        patch("quiabo.health.check_tesseract") as mock_tesseract,
    ):
        mock_cache.return_value = expected["redis_cache"]
        mock_broker.return_value = expected["redis_broker"]
        mock_postgres.return_value = expected["postgres"]
        mock_tesseract.return_value = expected["tesseract"]

        response = client.get("/health")

        assert response.status_code == (
            503 if unhealthy_checks else 200
        )

        assert response.json == {
            "default": {
                "message": "Application is running",
                "success": True,
            },
            **expected,
        }

        mock_cache.assert_called_once_with()
        mock_broker.assert_called_once_with()
        mock_postgres.assert_called_once_with()
        mock_tesseract.assert_called_once_with()


def test_redis_cache_success(app):
    """Test successful Redis cache healthcheck."""
    with app.app_context():
        with patch("quiabo.health.Redis.from_url") as mock_redis:
            mock_client = mock_redis.return_value.__enter__.return_value
            mock_client.ping.return_value = True

            result = check_redis_cache()

            assert result["success"] is True
            assert result["message"] == "Redis cache is responding"

            mock_redis.assert_called_once_with(
                app.config["CACHE_REDIS_URL"],
                socket_connect_timeout=2,
                socket_timeout=2,
            )
            mock_client.ping.assert_called_once_with()


def test_redis_cache_ping_failure(app):
    """Test unsuccessful Redis cache ping."""
    with app.app_context():
        with patch("quiabo.health.Redis.from_url") as mock_redis:
            mock_client = mock_redis.return_value.__enter__.return_value
            mock_client.ping.return_value = False

            result = check_redis_cache()

            assert result["success"] is False
            assert result["message"] == "Redis cache is not responding"


def test_redis_cache_connection_error(app):
    """Test Redis cache connection failure."""
    with app.app_context():
        with patch("quiabo.health.Redis.from_url") as mock_redis:
            mock_client = mock_redis.return_value.__enter__.return_value
            mock_client.ping.side_effect = RedisConnectionError("Connection refused")

            result = check_redis_cache()

            assert result["success"] is False
            assert result["message"] == "Redis cache is not responding"


def test_redis_broker_success(app):
    """Test successful Redis broker healthcheck."""
    with app.app_context():
        with patch("quiabo.health.Redis.from_url") as mock_redis:
            mock_client = mock_redis.return_value.__enter__.return_value
            mock_client.ping.return_value = True

            result = check_redis_broker()

            assert result["success"] is True
            assert result["message"] == "Redis broker is responding"

            mock_redis.assert_called_once_with(
                app.config["CELERY"]["broker_url"],
                socket_connect_timeout=2,
                socket_timeout=2,
            )
            mock_client.ping.assert_called_once_with()


def test_redis_broker_connection_error(app):
    """Test Redis broker connection failure."""
    with app.app_context():
        with patch("quiabo.health.Redis.from_url") as mock_redis:
            mock_client = mock_redis.return_value.__enter__.return_value
            mock_client.ping.side_effect = RedisConnectionError("Connection refused")

            result = check_redis_broker()

            assert result["success"] is False
            assert result["message"] == "Redis broker is not responding"


def test_postgres_success(app):
    """Test successful PostgreSQL healthcheck."""
    with app.app_context():
        with patch("quiabo.health.create_engine") as mock_create_engine:
            mock_engine = mock_create_engine.return_value
            mock_connection = mock_engine.connect.return_value.__enter__.return_value

            result = check_postgres()

            assert result["success"] is True
            assert result["message"] == "PostgreSQL is responding"

            mock_create_engine.assert_called_once()
            mock_engine.connect.assert_called_once_with()
            mock_connection.execute.assert_called_once()
            mock_engine.dispose.assert_called_once_with()

            args, kwargs = mock_create_engine.call_args
            assert args[0].drivername == "postgresql+psycopg"
            assert kwargs["connect_args"] == {"connect_timeout": 2}

            statement = mock_connection.execute.call_args.args[0]
            assert str(statement) == "SELECT 1"


def test_postgres_connection_error(app):
    """Test PostgreSQL connection failure."""
    with app.app_context():
        with patch("quiabo.health.create_engine") as mock_create_engine:
            mock_engine = mock_create_engine.return_value
            mock_engine.connect.side_effect = OperationalError(
                None, None, Exception("Connection refused")
            )

            result = check_postgres()

            assert result["success"] is False
            assert result["message"] == "PostgreSQL is not responding"

            mock_engine.dispose.assert_called_once_with()


def test_postgres_query_error(app):
    """Test PostgreSQL query failure."""
    with app.app_context():
        with patch("quiabo.health.create_engine") as mock_create_engine:
            mock_engine = mock_create_engine.return_value
            mock_connection = mock_engine.connect.return_value.__enter__.return_value
            mock_connection.execute.side_effect = OperationalError(
                None, None, Exception("Query failed")
            )

            result = check_postgres()

            assert result["success"] is False
            assert result["message"] == "PostgreSQL is not responding"

            mock_engine.dispose.assert_called_once_with()


def test_tesseract_success():
    """Test successful Tesseract healthcheck."""
    with patch("quiabo.health.subprocess.run") as mock_run:
        result = check_tesseract()

        assert result["success"] is True
        assert result["message"] == "Tesseract is available"

        mock_run.assert_called_once_with(
            ["tesseract", "--version"],
            capture_output=True,
            timeout=2,
            check=True,
        )


def test_tesseract_not_found():
    """Test healthcheck when Tesseract is not installed."""
    with patch("quiabo.health.subprocess.run") as mock_run:
        mock_run.side_effect = FileNotFoundError()

        result = check_tesseract()

        assert result["success"] is False
        assert result["message"] == "Tesseract is not available"


def test_tesseract_os_error():
    """Test healthcheck when Tesseract cannot be executed."""
    with patch("quiabo.health.subprocess.run") as mock_run:
        mock_run.side_effect = PermissionError("Permission denied")

        result = check_tesseract()

        assert result["success"] is False
        assert result["message"] == "Tesseract is not available"


def test_tesseract_timeout():
    """Test healthcheck when Tesseract does not respond."""
    with patch("quiabo.health.subprocess.run") as mock_run:
        mock_run.side_effect = subprocess.TimeoutExpired(
            cmd=["tesseract", "--version"],
            timeout=2,
        )

        result = check_tesseract()

        assert result["success"] is False
        assert result["message"] == "Tesseract is not available"


def test_tesseract_nonzero_exit():
    """Test healthcheck when Tesseract exits unsuccessfully."""
    with patch("quiabo.health.subprocess.run") as mock_run:
        mock_run.side_effect = subprocess.CalledProcessError(
            returncode=1,
            cmd=["tesseract", "--version"],
        )

        result = check_tesseract()

        assert result["success"] is False
        assert result["message"] == "Tesseract is not available"
