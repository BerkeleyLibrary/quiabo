"""Routes for submitting and managing OCR jobs."""

import traceback
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from celery.result import AsyncResult
from flask import Blueprint, current_app, request

from quiabo.estimation import calculate_job_size, estimate_completion_at
from quiabo.job_timing import get_timing, save_submission
from quiabo.tasks import run_tesseract_job, validate_language_input

bp = Blueprint("jobs", __name__, url_prefix="/jobs")


@bp.post("")
def create_job():
    """Submit a new OCR job."""
    job = request.get_json()

    unexpected_fields = set(job.keys()) - {"filelist", "languages", "correlation_id"}
    if unexpected_fields:
        current_app.logger.warning(
            "Ignoring unexpected job parameters: %s", ", ".join(unexpected_fields)
        )

    try:
        for field in ("filelist", "languages"):
            if field not in job:
                raise ValueError(f"{field} is required")

        validate_language_input(job["languages"])

        filelist = Path(job["filelist"])

        if not filelist.is_file():
            raise FileNotFoundError(f"{filelist} does not exist or is not a file")

        job_size = calculate_job_size(filelist)

    except (ValueError, FileNotFoundError) as error:
        return _error_response(error, 422)
    except OSError as error:
        return _error_response(error, 500)

    try:
        throughput = current_app.config["OCR_THROUGHPUT_BYTES_PER_SECOND"]
        submitted_at = datetime.now(timezone.utc)

        estimated_completion_at = estimate_completion_at(
            job_size,
            throughput,
            submitted_at,
        )

        job_id = str(uuid4())
        estimate = job_size / throughput
        if not save_submission(job_id, submitted_at, estimate):
            raise RuntimeError("Could not save OCR job timing")

        run_tesseract_job.apply_async(
            task_id=job_id,
            args=[job["filelist"], job["languages"]],
            kwargs={"correlation_id": job.get("correlation_id")},
            headers={"submitted_at": submitted_at.isoformat()},
        )
    except Exception as error:  # pylint: disable=broad-exception-caught
        return _error_response(error, 500)

    return {
        "job_id": job_id,
        "status": "PENDING",
        "job_status": f"/jobs/{job_id}",
        "estimated_completion_at": estimated_completion_at.isoformat(),
        "submitted_at": submitted_at.isoformat(),
        "started_at": None,
        "estimated_processing_seconds": estimate,
    }, 202


@bp.get("/<job_id>")
def get_job(job_id: str):
    """Get the status of an OCR job."""
    celery_result = AsyncResult(job_id)

    response = {
        "id": job_id,
        "status": celery_result.state,
        **get_timing(job_id),
    }

    if celery_result.state == "SUCCESS":
        response["result"] = celery_result.result
        response["date_done"] = celery_result.date_done.isoformat()

    if celery_result.state == "FAILURE":
        response["result"] = str(celery_result.result)
        response["traceback"] = celery_result.traceback

    return response, 200


def _error_response(error: Exception, status_code: int):
    """Build error response."""
    return {
        "status": "ERROR",
        "result": str(error),
        "traceback": traceback.format_exc(),
    }, status_code
