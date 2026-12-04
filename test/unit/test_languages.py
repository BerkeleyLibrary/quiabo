"""Tests for Tesseract language discovery and the HTTP endpoint."""

from unittest.mock import Mock

import pytest
from celery.exceptions import TimeoutError as CeleryTimeoutError
from kombu.exceptions import OperationalError
from redis.exceptions import RedisError

from quiabo.cache import LANGUAGES_CACHE_KEY
from quiabo import languages, tasks


def test_discovery_task_updates_shared_cache(monkeypatch):
    """The worker stores discovered languages without an expiry."""
    discover = Mock(return_value=["eng", "osd"])
    cache_set = Mock()
    monkeypatch.setattr(tasks, "get_languages", discover)
    monkeypatch.setattr(tasks.cache, "set", cache_set)

    assert tasks.get_installed_tesseract_languages.run() == ["eng", "osd"]
    discover.assert_called_once_with()
    cache_set.assert_called_once_with(LANGUAGES_CACHE_KEY, ["eng", "osd"], timeout=0)


def test_discovery_task_logs_tesseract_failure(monkeypatch, caplog):
    """The worker logs an expected discovery error before raising its own type."""
    monkeypatch.setattr(
        tasks, "get_languages", Mock(side_effect=tasks.TesseractNotFoundError())
    )

    with pytest.raises(tasks.LanguageDiscoveryError):
        tasks.get_installed_tesseract_languages.run()

    assert "Unable to discover Tesseract languages" in caplog.text


def test_discovery_task_logs_cache_failure(monkeypatch, caplog):
    """The worker logs a cache error and raises its own failure type."""
    monkeypatch.setattr(tasks, "get_languages", Mock(return_value=["eng"]))
    monkeypatch.setattr(
        tasks.cache,
        "set",
        Mock(side_effect=RedisError("cache unavailable")),
    )

    with pytest.raises(tasks.LanguageDiscoveryError) as raised:
        tasks.get_installed_tesseract_languages.run()

    assert "cache unavailable" in caplog.text
    assert str(raised.value) == "cache unavailable"


def test_languages_cache_hit(client, monkeypatch):
    """A cache hit returns JSON without dispatching work."""
    monkeypatch.setattr(languages.cache, "get", Mock(return_value=["eng", "osd"]))
    dispatch = Mock()
    monkeypatch.setattr(languages.get_installed_tesseract_languages, "apply_async", dispatch)

    response = client.get("/languages")

    assert response.status_code == 200
    assert response.json == {"languages": ["eng", "osd"]}
    dispatch.assert_not_called()


def test_languages_cache_miss(client, monkeypatch):
    """A miss waits for discovery on a worker."""
    monkeypatch.setattr(languages.cache, "get", Mock(return_value=None))
    result = Mock()
    result.get.return_value = ["eng"]
    dispatch = Mock(return_value=result)
    monkeypatch.setattr(languages.get_installed_tesseract_languages, "apply_async", dispatch)

    response = client.get("/languages")

    assert response.status_code == 200
    assert response.json == {"languages": ["eng"]}
    dispatch.assert_called_once_with()
    result.get.assert_called_once_with(timeout=30)


def test_languages_refresh(client, monkeypatch):
    """Refresh invalidates the shared value and asks a worker."""
    delete = Mock()
    read = Mock()
    monkeypatch.setattr(languages.cache, "delete", delete)
    monkeypatch.setattr(languages.cache, "get", read)
    result = Mock()
    result.get.return_value = ["spa"]
    monkeypatch.setattr(
        languages.get_installed_tesseract_languages,
        "apply_async", Mock(return_value=result)
    )

    response = client.get("/languages?refresh=TRUE")

    assert response.status_code == 200
    assert response.json == {"languages": ["spa"]}
    delete.assert_called_once_with(LANGUAGES_CACHE_KEY)
    read.assert_not_called()


def test_languages_timeout(client, monkeypatch, caplog):
    """A worker timeout is reported to the caller."""
    monkeypatch.setattr(languages.cache, "get", Mock(return_value=None))
    result = Mock()
    result.get.side_effect = CeleryTimeoutError("worker deadline exceeded")
    monkeypatch.setattr(
        languages.get_installed_tesseract_languages,
        "apply_async", Mock(return_value=result)
    )

    response = client.get("/languages")

    assert response.status_code == 504
    assert "error" in response.json
    assert "worker deadline exceeded" in caplog.text


def test_languages_worker_failure(client, monkeypatch, caplog):
    """A worker failure is reported without exposing its details."""
    monkeypatch.setattr(languages.cache, "get", Mock(return_value=None))
    result = Mock()
    result.get.side_effect = tasks.LanguageDiscoveryError("language pack unavailable")
    monkeypatch.setattr(
        languages.get_installed_tesseract_languages,
        "apply_async", Mock(return_value=result)
    )

    response = client.get("/languages")

    assert response.status_code == 503
    assert "language pack unavailable" not in response.get_data(as_text=True)
    assert "language pack unavailable" in caplog.text


def test_languages_broker_failure(client, monkeypatch, caplog):
    """Broker errors return a generic response and log their message."""
    monkeypatch.setattr(languages.cache, "get", Mock(return_value=None))
    monkeypatch.setattr(
        languages.get_installed_tesseract_languages,
        "apply_async", Mock(side_effect=OperationalError("broker unavailable"))
    )

    response = client.get("/languages")

    assert response.status_code == 503
    assert "broker unavailable" in caplog.text


def test_languages_unexpected_failure_propagates(client, monkeypatch):
    """Unexpected programming errors are not hidden as service failures."""
    monkeypatch.setattr(languages.cache, "get", Mock(side_effect=RuntimeError("bug")))

    with pytest.raises(RuntimeError, match="bug"):
        client.get("/languages")
