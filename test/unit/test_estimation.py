"""Tests for OCR job processing time estimation."""

from datetime import datetime, timedelta, timezone

import pytest

from quiabo.estimation import calculate_job_size, estimate_completion_at


def test_calculate_job_size(tmp_path):
    """Calculate the combined size of images in a file list."""
    image1 = tmp_path / "image1.tif"
    image2 = tmp_path / "image2.tif"

    image1.write_bytes(b"a" * 1000)
    image2.write_bytes(b"b" * 2000)

    filelist = tmp_path / "filelist.txt"
    filelist.write_text(f"{image1}\n{image2}\n", encoding="utf-8")

    assert calculate_job_size(filelist) == 3000


def test_calculate_job_size_ignores_blank_lines(tmp_path):
    """Blank lines do not contribute to the job size."""
    image = tmp_path / "image1.tif"
    image.write_bytes(b"a" * 1000)

    filelist = tmp_path / "filelist.txt"
    filelist.write_text(f"\n{image}\n\n  \n", encoding="utf-8")

    assert calculate_job_size(filelist) == 1000


def test_calculate_job_size_empty_filelist(tmp_path):
    """An empty file list has a job size of zero."""
    filelist = tmp_path / "filelist.txt"
    filelist.touch()

    assert calculate_job_size(filelist) == 0


def test_calculate_job_size_missing_image(tmp_path):
    """Raise an error when a referenced image does not exist."""
    filelist = tmp_path / "filelist.txt"
    filelist.write_text(
        f"{tmp_path / 'missing.tif'}\n", encoding="utf-8"
    )

    with pytest.raises(FileNotFoundError):
        calculate_job_size(filelist)


def test_calculate_job_size_missing_filelist(tmp_path):
    """Raise an error when the file list does not exist."""
    with pytest.raises(FileNotFoundError):
        calculate_job_size(tmp_path / "missing.txt")


def test_estimate_completion_at():
    """Estimate completion based on job size and throughput."""
    submitted_at = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)

    result = estimate_completion_at(
        10_000_000, 500_000, submitted_at
    )

    assert result == submitted_at + timedelta(seconds=20)


def test_estimate_completion_at_fractional_seconds():
    """Preserve fractional seconds in the completion estimate."""
    submitted_at = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)

    result = estimate_completion_at(
        750_000, 500_000, submitted_at
    )

    assert result == submitted_at + timedelta(seconds=1.5)


def test_estimate_completion_at_zero_job_size():
    """A zero-byte job has no estimated processing duration."""
    submitted_at = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)

    assert estimate_completion_at(0, 500_000, submitted_at) == submitted_at


@pytest.mark.parametrize("throughput", [0, -500_000])
def test_estimate_completion_at_invalid_throughput(throughput):
    """Throughput must be greater than zero."""
    submitted_at = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)

    with pytest.raises(ValueError, match="Throughput must be greater than zero"):
        estimate_completion_at(1000, throughput, submitted_at)


def test_estimate_completion_at_negative_job_size():
    """Job size must not be negative."""
    submitted_at = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)

    with pytest.raises(ValueError, match="Job size must not be negative"):
        estimate_completion_at(-1000, 500_000, submitted_at)
