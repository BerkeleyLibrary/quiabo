"""Shared timing metadata for OCR jobs."""

from datetime import datetime

from quiabo.cache import cache

# Keep timing available through long queues and the default result lifetime.
TIMING_TTL_SECONDS = 7 * 24 * 60 * 60


def save_submission(job_id: str, submitted_at: datetime, estimate: float) -> bool:
    """Save the submission timestamps before publishing the task."""
    return cache.set(
        f"ocr-timing:{job_id}:submission",
        {"submitted_at": submitted_at.isoformat(), "estimated_processing_seconds": estimate},
        timeout=TIMING_TTL_SECONDS,
    )


def record_start(job_id: str, started_at: datetime) -> None:
    """Record only the first worker start, including across Celery retries."""
    cache.add(f"ocr-timing:{job_id}:start", started_at.isoformat(), timeout=TIMING_TTL_SECONDS)


def get_timing(job_id: str) -> dict:
    """Read the timing metadata for a job submitted with timing support."""
    submission = cache.get(f"ocr-timing:{job_id}:submission")
    if submission is None:
        return {}
    return {**submission, "started_at": cache.get(f"ocr-timing:{job_id}:start")}
