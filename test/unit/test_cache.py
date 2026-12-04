"""Tests for Flask-Caching configuration."""

import pytest

from quiabo import create_app
from quiabo.cache import cache


def test_cache_config_from_environment(monkeypatch):
    """The shared cache backend and URL follow QUIABO_ overrides."""
    monkeypatch.setenv("QUIABO_CACHE_TYPE", "SimpleCache")
    monkeypatch.setenv("QUIABO_CACHE_REDIS_URL", "redis://example.invalid:6379/2")

    app = create_app()

    assert app.config["CACHE_TYPE"] == "SimpleCache"
    assert app.config["CACHE_REDIS_URL"] == "redis://example.invalid:6379/2"


@pytest.mark.filterwarnings("ignore:Flask-Caching.*NullCache:UserWarning")
def test_cache_defaults_to_null_cache(monkeypatch):
    """An app without cache settings does not require a Redis server."""
    monkeypatch.delenv("QUIABO_CACHE_TYPE", raising=False)
    monkeypatch.delenv("QUIABO_CACHE_REDIS_URL", raising=False)

    app = create_app()

    with app.app_context():
        assert type(cache.cache).__name__ == "NullCache"
        assert cache.set("test_null_cache", ["eng"]) is True
        assert cache.get("test_null_cache") is None
