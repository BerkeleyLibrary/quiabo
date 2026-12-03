"""Utilities for estimating OCR job processing times."""

from datetime import datetime, timedelta
from pathlib import Path

def calculate_job_size(filelist: Path) -> int:
    """Return the combined size in bytes of images in a file list."""
    total_bytes = 0

    with filelist.open("r", encoding="utf-8") as f:
        for line in f:
            image_path = line.strip()

            if image_path:
                total_bytes += Path(image_path).stat().st_size

    return total_bytes

def estimate_completion_at(
    job_size: int,
    throughput: int,
    submitted_at: datetime,
) -> datetime:
    """Estimate job completion time based on image size and throughput."""
    if throughput <= 0:
        raise ValueError("Throughput must be greater than zero")

    if job_size < 0:
        raise ValueError("Job size must not be negative")

    processing_seconds = job_size / throughput

    return submitted_at + timedelta(seconds=processing_seconds)
