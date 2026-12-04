"""Routes for submitting and managing OCR jobs."""

import traceback
from datetime import datetime, timezone
from pathlib import Path

from celery.result import AsyncResult
from flask import Blueprint, current_app, request

from quiabo.tasks import run_tesseract_job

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

        if not isinstance(job["languages"], list):
            raise ValueError("languages must be a list")

        if not job["languages"]:
            raise ValueError("languages must not be empty")

        if any(
            isinstance(language, str) and "+" in language
            for language in job["languages"]
        ):
            raise ValueError("languages entries must not contain '+'")

        filelist = Path(job["filelist"])

        if not filelist.is_file():
            raise FileNotFoundError(f"{filelist} does not exist or is not a file")

    except (ValueError, FileNotFoundError) as error:
        return _error_response(error, 422)

    try:
        celery_result = run_tesseract_job.apply_async(
            args=[job["filelist"], job["languages"]],
            kwargs={"correlation_id": job.get("correlation_id")},
            headers={
                "submitted_at": datetime.now(timezone.utc).isoformat(),
            },
        )
    except Exception as error:  # pylint: disable=broad-exception-caught
        return _error_response(error, 500)

    return {
        "job_id": celery_result.id,
        "status": "PENDING",
        "job_status": f"/jobs/{celery_result.id}",
    }, 202


@bp.get("/<job_id>")
def get_job(job_id: str):
    """Get the status of an OCR job."""
    celery_result = AsyncResult(job_id)

    response = {
        "id": job_id,
        "status": celery_result.state,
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
