"""Celery tasks for running OCR jobs."""

import errno
import hashlib
import socket
import time
from datetime import datetime, timezone
from flask import current_app
from pathlib import Path
from typing import List, Optional, cast

from celery import shared_task
from celery.utils.log import get_task_logger
from redis.exceptions import RedisError

# directly imports run_tesseract which is not explicitly exported by the pytesseract package
# The two exported functions we could use force a tmp file to be created and then deleted.
from pytesseract.pytesseract import (
    TesseractError,
    TesseractNotFoundError,
    get_languages,
    run_tesseract,
)

from quiabo.cache import LANGUAGES_CACHE_KEY, cache

from quiabo.job_timing import record_start

logger = get_task_logger(__name__)


class LanguageDiscoveryError(RuntimeError):
    """An expected failure while discovering or caching worker languages."""


@shared_task
def get_installed_tesseract_languages() -> list[str]:
    """Discover language packs on a worker and update the shared cache.

    See https://tesseract-ocr.github.io/tessdoc/Data-Files-in-different-versions.html
    for Tesseract language codes.

    :return: The installed Tesseract language codes.
    :rtype: list[str]
    """
    try:
        languages = cast(list[str], get_languages())
        cache.set(LANGUAGES_CACHE_KEY, languages, timeout=0)
    except (TesseractNotFoundError, TesseractError, RedisError) as error:
        logger.error("Unable to discover Tesseract languages: %s", error)
        raise LanguageDiscoveryError(str(error)) from None
    return languages


def is_retryable_error(error: Exception) -> bool:
    """Return True for transient OS errors that may succeed on retry."""
    return isinstance(error, OSError) and error.errno in {
        errno.EAGAIN,
        errno.ETIMEDOUT,
    }


def validate_language_input(languages: object) -> None:
    """Check the format of an OCR job's language list.

    The API and worker use this check to require a nonempty list of nonblank
    strings, each without a '+' separator. The check needs no Tesseract
    installation.

    :param languages: Requested Tesseract language codes.
    :type languages: object
    :raises ValueError: If the language list is malformed.
    """
    if not isinstance(languages, list):
        raise ValueError("languages must be a list")
    if not languages:
        raise ValueError("languages must not be empty")

    for language in languages:
        if not isinstance(language, str) or not language.strip():
            raise ValueError("languages entries must be nonempty strings")
        if "+" in language:
            raise ValueError("languages entries must not contain '+'")


def validate_languages(languages: List[str], **extra: Optional[str]) -> None:
    """Check the requested languages against the OCR worker's installed packs.

    This function calls :func:`validate_language_input` before querying
    the worker's local Tesseract installation. It logs a warning when at
    least one requested pack is installed and others are missing.

    :param languages: Requested Tesseract language codes.
    :type languages: List[str]
    :param **extra: Extra fields for the warning log record.
    :type **extra: Optional[str]
    :raises ValueError: If the language list is malformed.
    :raises LanguageDiscoveryError: If Tesseract is unavailable or discovery fails.
    :raises RuntimeError: If none of the requested packs are installed.
    """
    validate_language_input(languages)

    try:
        installed = set(get_languages())
    except (TesseractNotFoundError, TesseractError) as error:
        raise LanguageDiscoveryError(f"Unable to discover Tesseract languages: {error}") from error

    missing = [language for language in languages if language not in installed]
    if len(missing) == len(languages):
        raise RuntimeError(f"No requested Tesseract languages are installed: {languages!r}")

    if missing:
        logger.warning(
            "Some requested Tesseract languages are not installed: %r",
            missing,
            extra=extra,
        )


@shared_task(bind=True)
def run_tesseract_job(
    self,
    filelist: str,
    languages: list[str],
    correlation_id: str | None = None,
) -> dict:
    """Run Tesseract over the files listed in filelist and write output PDF."""

    started = time.perf_counter()
    started_at = datetime.now(timezone.utc)
    queue_wait_seconds = None
    submitted_at = (self.request.headers or {}).get("submitted_at")

    if submitted_at:
        try:
            submitted = datetime.fromisoformat(submitted_at)
            if submitted.utcoffset() is None:
                raise ValueError("Submission timestamp has no timezone")

            if self.request.id is not None:
                record_start(self.request.id, started_at)

            queue_wait_seconds = max(
                0.0,
                round(
                    (started_at - submitted).total_seconds(),
                    3,
                ),
            )
        except (ValueError, TypeError, OverflowError):
            logger.warning("Invalid Celery submission timestamp: %s", submitted_at)

    tesseract_seconds = None
    image_count = None
    status = "failure"
    error_type = None
    validation_complete = False

    try:
        # is filelist a valid file with at least one line?  If not, raise an error.
        filelist_path = Path(filelist)
        if not filelist_path.is_file():
            raise FileNotFoundError(
                f"File list {filelist} does not exist or is not a file."
            )

        with filelist_path.open("r", encoding="utf-8") as f:
            image_count = sum(1 for line in f if line.strip())

        if image_count == 0:
            raise ValueError(f"File list {filelist} is empty.")

        validation_complete = True
        validate_languages(
            languages, job_id=self.request.id, correlation_id=correlation_id
        )

        # output_parent will be something like '/path/to/derivatives/{images_dir_name}'
        # output, or base name of the pdf, will look like '/path/to/derivatives/C124862721/C124862721'
        # tesseract appends the .pdf extension

        output_parent = filelist_path.parent
        output = str(output_parent / output_parent.name)

        # The state update does not need any meta, unless we want it for debugging or tracking.
        self.update_state(
            state="STARTED",
            meta={"filelist": filelist, "languages": languages},
        )

        kwargs = {
            "input_filename": filelist,
            "output_filename_base": output,
            "extension": "pdf",
            "lang": "+".join(languages),
        }

        output_path = Path(f"{output}.pdf")

        tesseract_started = time.perf_counter()
        try:
            run_tesseract(**kwargs)
        finally:
            tesseract_seconds = round(
                time.perf_counter() - tesseract_started, 3
            )

        if not output_path.is_file():
            raise FileNotFoundError(
                f"Tesseract did not create expected PDF: {output_path}"
            )

        with output_path.open("rb") as f:
            sha256 = hashlib.file_digest(f, "sha256").hexdigest()

        status = "success"

    except Exception as e:
        error_type = type(e).__name__

        if is_retryable_error(e):
            if self.request.retries < current_app.config["OCR_MAX_RETRIES"]:
                status = "retry"
            else:
                logger.error(
                    "Tesseract retries exhausted: %s",
                    e,
                    extra={
                        "job_id": self.request.id,
                        "correlation_id": correlation_id,
                    },
                )

            retry_delay = current_app.config["OCR_RETRY_BACKOFF"] * (2 ** self.request.retries)

            raise self.retry(
                exc=e,
                countdown=retry_delay,
                max_retries=current_app.config["OCR_MAX_RETRIES"],
            )

        logger.error(
            "Error running Tesseract: %s",
            e,
            extra={"job_id": self.request.id, "correlation_id": correlation_id},
        )

        if not validation_complete and isinstance(e, (FileNotFoundError, ValueError)):
            raise

        raise RuntimeError(f"Error running Tesseract: {e}") from e

    finally:
        duration_seconds = round(time.perf_counter() - started, 3)

        logger.info(
            "OCR job finished",
            extra={
                "event": "ocr_job_finished",
                "job_id": self.request.id,
                "correlation_id": correlation_id,
                "status": status,
                "duration_seconds": duration_seconds,
                "tesseract_seconds": tesseract_seconds,
                "queue_wait_seconds": queue_wait_seconds,
                "image_count": image_count,
                "languages": languages,
                "worker_hostname": socket.gethostname(),
                "error_type": error_type,
            },
        )

    return {"output_path": str(output_path), "sha256": sha256}
