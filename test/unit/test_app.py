"""Tests for Flask application configuration."""

from quiabo import create_app


def test_default_ocr_retry_config(monkeypatch):
    """OCR retry settings have sensible defaults."""
    monkeypatch.delenv("QUIABO_OCR_MAX_RETRIES", raising=False)
    monkeypatch.delenv("QUIABO_OCR_RETRY_BACKOFF", raising=False)

    app = create_app()

    assert app.config["OCR_MAX_RETRIES"] == 3
    assert app.config["OCR_RETRY_BACKOFF"] == 30


def test_ocr_retry_config_from_environment(monkeypatch):
    """Environment variables override OCR retry defaults."""
    monkeypatch.setenv("QUIABO_OCR_MAX_RETRIES", "5")
    monkeypatch.setenv("QUIABO_OCR_RETRY_BACKOFF", "60")

    app = create_app()

    assert app.config["OCR_MAX_RETRIES"] == 5
    assert app.config["OCR_RETRY_BACKOFF"] == 60

def test_default_ocr_throughput_config(monkeypatch):
    """OCR throughput has a sensible default."""
    monkeypatch.delenv(
        "QUIABO_OCR_THROUGHPUT_BYTES_PER_SECOND", raising=False
    )

    app = create_app()

    assert app.config["OCR_THROUGHPUT_BYTES_PER_SECOND"] == 500_000


def test_ocr_throughput_config_from_environment(monkeypatch):
    """Environment variable overrides the OCR throughput default."""
    monkeypatch.setenv(
        "QUIABO_OCR_THROUGHPUT_BYTES_PER_SECOND", "750000"
    )

    app = create_app()

    assert app.config["OCR_THROUGHPUT_BYTES_PER_SECOND"] == 750_000
