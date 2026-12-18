"""Tests for the jobs endpoints."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from quiabo.job_timing import get_timing, record_start


def test_create_job(client, tmp_path, monkeypatch):
    """POST /jobs returns an accepted response with an estimated completion time."""
    fake_result = Mock()
    fake_result.id = "12345"
    apply_async = Mock(return_value=fake_result)

    monkeypatch.setattr(
        "quiabo.jobs.run_tesseract_job.apply_async", apply_async
    )

    image1 = tmp_path / "image1.tif"
    image2 = tmp_path / "image2.tif"

    image1.write_bytes(b"a" * 500_000)
    image2.write_bytes(b"b" * 1_000_000)

    filelist = tmp_path / "filelist.txt"
    filelist.write_text(f"{image1}\n{image2}\n", encoding="utf-8")

    monkeypatch.setitem(
        client.application.config,
        "OCR_THROUGHPUT_BYTES_PER_SECOND",
        500_000,
    )

    job = {
        "filelist": str(filelist),
        "languages": ["eng"],
        "correlation_id": "mokelumne-test-123",
    }

    response = client.post("/jobs", json=job)

    apply_async.assert_called_once()

    call_kwargs = apply_async.call_args.kwargs

    assert call_kwargs["task_id"]
    assert call_kwargs["args"] == [str(filelist), ["eng"]]
    assert call_kwargs["kwargs"] == {
        "correlation_id": "mokelumne-test-123",
    }

    submitted_at = datetime.fromisoformat(
        call_kwargs["headers"]["submitted_at"]
    )

    assert submitted_at.tzinfo is not None
    assert submitted_at <= datetime.now(timezone.utc)

    assert response.status_code == 202
    with client.application.app_context():
        job_id = call_kwargs["task_id"]
        assert get_timing(job_id)["started_at"] is None
        first_start = submitted_at + timedelta(seconds=4)
        record_start(job_id, first_start)
        record_start(job_id, first_start + timedelta(seconds=2))
        assert get_timing(job_id)["started_at"] == first_start.isoformat()
    result = Mock(state="SUCCESS", date_done=first_start + timedelta(seconds=3))
    result.result = {"output_path": "/fixture/result.pdf"}
    monkeypatch.setattr("quiabo.jobs.AsyncResult", Mock(return_value=result))
    status = client.get(f"/jobs/{job_id}").json
    assert status["status"] == "SUCCESS"
    assert status["submitted_at"] == submitted_at.isoformat()
    assert status["started_at"] == first_start.isoformat()
    assert status["estimated_processing_seconds"] == 3.0

    expected_completion = submitted_at + timedelta(seconds=3)

    assert response.json == {
        "job_id": job_id,
        "status": "PENDING",
        "job_status": f"/jobs/{job_id}",
        "estimated_completion_at": expected_completion.isoformat(),
        "submitted_at": submitted_at.isoformat(),
        "started_at": None,
        "estimated_processing_seconds": 3.0,
    }


def test_create_job_warns_on_unexpected_parameters(
    client, tmp_path, monkeypatch, caplog
):
    """POST /jobs warns about extra parameters and still accepts the job."""
    fake_result = Mock()
    fake_result.id = "12345"
    monkeypatch.setattr(
        "quiabo.jobs.run_tesseract_job.apply_async",
        Mock(return_value=fake_result),
    )

    filelist = tmp_path / "filelist.txt"
    filelist.touch()

    response = client.post(
        "/jobs",
        json={
            "filelist": str(filelist),
            "languages": ["eng"],
            "unexpected": "value",
        },
    )

    assert response.status_code == 202
    assert any(
        "Ignoring unexpected job parameters: unexpected" in record.message
        for record in caplog.records
    )


def test_create_job_requires_filelist(client):
    """POST /jobs returns 422 when filelist is missing."""
    job = {
        "languages": ["eng"],
    }

    response = client.post("/jobs", json=job)

    assert response.status_code == 422
    assert response.json["status"] == "ERROR"
    assert "filelist is required" in response.json["result"]
    assert "traceback" in response.json


def test_create_job_requires_existing_filelist(client):
    """POST /jobs returns 422 when a filelist does not exist."""
    job = {
        "filelist": "/srv/test/does-not-exist.txt",
        "languages": ["eng"],
    }

    response = client.post("/jobs", json=job)

    assert response.status_code == 422
    assert response.json["status"] == "ERROR"
    assert "does not exist" in response.json["result"]
    assert "traceback" in response.json


def test_create_job_requires_languages(client, tmp_path):
    """POST /jobs returns 422 when languages is missing."""
    filelist = tmp_path / "filelist.txt"
    filelist.touch()

    job = {
        "filelist": str(filelist),
    }

    response = client.post("/jobs", json=job)

    assert response.status_code == 422
    assert response.json["status"] == "ERROR"
    assert "languages is required" in response.json["result"]
    assert "traceback" in response.json


def test_create_job_requires_languages_not_empty(client, tmp_path):
    """POST /jobs returns 422 when languages is empty."""
    filelist = tmp_path / "filelist.txt"
    filelist.touch()

    job = {
        "filelist": str(filelist),
        "languages": [],
    }

    response = client.post("/jobs", json=job)

    assert response.status_code == 422
    assert response.json["status"] == "ERROR"
    assert "languages must not be empty" in response.json["result"]
    assert "traceback" in response.json


def test_create_job_requires_languages_list(client, tmp_path):
    """POST /jobs returns 422 when languages is not a list."""
    filelist = tmp_path / "filelist.txt"
    filelist.touch()

    job = {
        "filelist": str(filelist),
        "languages": "eng",
    }

    response = client.post("/jobs", json=job)

    assert response.status_code == 422
    assert response.json["status"] == "ERROR"
    assert "languages must be a list" in response.json["result"]
    assert "traceback" in response.json


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        pytest.param(
            "fra+deu", "languages entries must not contain '+'", id="combined-codes"
        ),
        pytest.param(
            "", "languages entries must be nonempty strings", id="empty-string"
        ),
        pytest.param(
            " ", "languages entries must be nonempty strings", id="whitespace-only"
        ),
        pytest.param(
            None, "languages entries must be nonempty strings", id="json-null"
        ),
    ],
)
def test_create_job_rejects_invalid_language_entry(
    client, tmp_path, monkeypatch, entry, message
):
    """Reject a malformed language entry before queueing the job."""
    filelist = tmp_path / "filelist.txt"
    filelist.touch()
    apply_async = Mock()
    monkeypatch.setattr("quiabo.jobs.run_tesseract_job.apply_async", apply_async)

    response = client.post(
        "/jobs",
        json={"filelist": str(filelist), "languages": ["eng", entry]},
    )

    assert response.status_code == 422
    assert response.json["status"] == "ERROR"
    assert response.json["result"] == message
    apply_async.assert_not_called()


def test_create_job_returns_500_when_queue_fails(client, tmp_path, monkeypatch):
    """POST /jobs returns 500 when queue fails."""
    filelist = tmp_path / "filelist.txt"
    filelist.touch()

    apply_async = Mock(side_effect=RuntimeError("queue unavailable"))
    monkeypatch.setattr(
        "quiabo.jobs.run_tesseract_job.apply_async", apply_async
    )

    response = client.post(
        "/jobs",
        json={
            "filelist": str(filelist),
            "languages": ["eng"],
        },
    )

    assert response.status_code == 500
    assert response.json["status"] == "ERROR"
    assert "queue unavailable" in response.json["result"]
    assert "traceback" in response.json


def test_create_job_requires_filelist_to_be_file(client, tmp_path):
    """POST /jobs returns 422 when filelist is not a file."""
    filelist = tmp_path / "filelist"
    filelist.mkdir()

    job = {
        "filelist": str(filelist),
        "languages": ["eng"],
    }

    response = client.post("/jobs", json=job)

    assert response.status_code == 422
    assert response.json["status"] == "ERROR"
    assert "does not exist or is not a file" in response.json["result"]
    assert "traceback" in response.json


def test_get_job_route_exists(client):
    """GET /jobs/<job_id> is a valid route."""
    response = client.get("/jobs/test-job-id")

    assert response.status_code != 404


def test_get_job_returns_celery_status(client, monkeypatch):
    """GET /jobs/<job_id> returns job's Celery status."""
    fake_result = SimpleNamespace(state="STARTED")

    monkeypatch.setattr(
        "quiabo.jobs.AsyncResult",
        lambda job_id: fake_result,
    )

    response = client.get("/jobs/test-job-id")

    assert response.status_code == 200
    assert response.json == {
        "id": "test-job-id",
        "status": "STARTED",
    }


def test_get_successful_job_returns_result(client, monkeypatch):
    """GET a successful job returns its result and completion date."""
    fake_result = SimpleNamespace(
        state="SUCCESS",
        result={
            "output_path": "/app/files/test.pdf",
            "sha256": "abc123",
        },
        date_done=datetime(2026, 9, 28, 16, 0, 0),
    )

    monkeypatch.setattr(
        "quiabo.jobs.AsyncResult",
        lambda job_id: fake_result,
    )

    response = client.get("/jobs/test-job-id")

    assert response.status_code == 200
    assert response.json == {
        "id": "test-job-id",
        "status": "SUCCESS",
        "result": {
            "output_path": "/app/files/test.pdf",
            "sha256": "abc123",
        },
        "date_done": "2026-09-28T16:00:00",
    }


def test_get_failed_job_returns_error(client, monkeypatch):
    """GET a failed job returns its error and traceback."""
    fake_result = SimpleNamespace(
        state="FAILURE",
        result="Tesseract failed",
        traceback="Traceback: something went horribly wrong",
    )

    monkeypatch.setattr(
        "quiabo.jobs.AsyncResult",
        lambda job_id: fake_result,
    )

    response = client.get("/jobs/test-job-id")

    assert response.status_code == 200
    assert response.json == {
        "id": "test-job-id",
        "status": "FAILURE",
        "result": "Tesseract failed",
        "traceback": "Traceback: something went horribly wrong",
    }

def test_create_job_requires_existing_images(client, tmp_path, monkeypatch):
    """POST /jobs rejects file lists referencing missing images."""
    apply_async = Mock()

    monkeypatch.setattr(
        "quiabo.jobs.run_tesseract_job.apply_async", apply_async
    )

    missing_image = tmp_path / "missing.tif"

    filelist = tmp_path / "filelist.txt"
    filelist.write_text(f"{missing_image}\n", encoding="utf-8")

    response = client.post("/jobs", json={
        "filelist": str(filelist),
        "languages": ["eng"],
    })

    assert response.status_code == 422
    assert response.json["status"] == "ERROR"
    assert str(missing_image) in response.json["result"]

    apply_async.assert_not_called()

def test_create_job_invalid_throughput(client, tmp_path, monkeypatch):
    """POST /jobs fails when OCR throughput is invalid."""
    apply_async = Mock()

    monkeypatch.setattr(
        "quiabo.jobs.run_tesseract_job.apply_async", apply_async
    )

    monkeypatch.setitem(
        client.application.config,
        "OCR_THROUGHPUT_BYTES_PER_SECOND",
        0,
    )

    image = tmp_path / "image1.tif"
    image.write_bytes(b"a" * 1000)

    filelist = tmp_path / "filelist.txt"
    filelist.write_text(f"{image}\n", encoding="utf-8")

    response = client.post("/jobs", json={
        "filelist": str(filelist),
        "languages": ["eng"],
    })

    assert response.status_code == 500
    assert response.json["status"] == "ERROR"
    assert "Throughput must be greater than zero" in response.json["result"]

    apply_async.assert_not_called()

def test_create_job_handles_filesystem_error(client, tmp_path, monkeypatch):
    """POST /jobs handles filesystem errors during job size calculation."""
    filelist = tmp_path / "filelist.txt"
    filelist.touch()

    apply_async = Mock()

    monkeypatch.setattr(
        "quiabo.jobs.run_tesseract_job.apply_async", apply_async
    )

    monkeypatch.setattr(
        "quiabo.jobs.calculate_job_size",
        Mock(side_effect=PermissionError("Permission denied")),
    )

    response = client.post("/jobs", json={
        "filelist": str(filelist),
        "languages": ["eng"],
    })

    assert response.status_code == 500
    assert response.json["status"] == "ERROR"
    assert "Permission denied" in response.json["result"]

    apply_async.assert_not_called()
