# ![quiabo logo](quiabo/static/quiabo.png) quiabo

`quiabo` is a backend web service for running OCR jobs implemented as a Flask and Celery application.

## Dependencies

Python dependencies are declared in `pyproject.toml`.

## Development

Spin up the application using Docker Compose. There are number of dependencies (Postgres and Redis) as well as Flask/Celery app components (`app`, `worker`, and optionially `flower`). Redis serves as the Celery broker (source of jobs) and Postgres is the Celery results backend.

In order to run Quiabo on the same system as [Mokelumne](https://github.com/BerkeleyLibrary/mokelumne) for development or integration testing, you need to symlink the `tmp` directory to Mokelumne's.  Otherwise, you will need to create an empty `tmp` directory before starting Quiabo.

```bash
# assuming mokelumne is installed in this project's parent...
ln -s ../mokelumne/tmp tmp

# or, if you do not have mokelumne installed locally, make an empty tmp directory:
# mkdir tmp

# Build the Docker image for app, worker, and flower
docker compose build

# Create the postgres database; only needed the first time
docker compose run --rm app bin/dbinit

# Start the Flask app, which will be running on http://localhost:8000/
docker compose up --detach

# Optionally start Flower, which is a dashboard for the Celery queue and
# will be running on http://localhost:5555/
docker compose up --profile flower --detach
```

## Testing & Linting

Once the stack is started, execute the tests by running `pytest` in one
of the running containers. Note that testing and linting dependencies are
not installed by default, so you'll need to do that too.

```bash
# Install the testing and linting dependencies
docker compose exec app pip install --no-cache-dir -e '.[test,lint]'

# Run all the tests
docker compose exec app pytest

# Run tests with a specific marker
# Example: only run the unit tests
docker compose exec app pytest -m unit
```

Test results/reports are written to `./artifacts/pytest`.

```bash
# pylint
docker compose exec app python -m pylint --persistent=n quiabo test

# pydoclint
docker compose exec app pydoclint quiabo test

# mypy
docker compose exec app python -m mypy --explicit-package-bases quiabo test
```

## Configuration

`quiabo`'s configuration is mostly handled by environment variables using Flask's
[`from_prefixed_env()`](https://flask.palletsprojects.com/en/stable/config/#configuring-from-environment-variables) method, using `QUIABO` as the
prefix.

Celery and Flask-Caching configuration is set using the same method (using `QUIABO_CELERY` and `QUIABO_CACHE` respectively). The following environment variables are supported. The Celery broker and result
backend settings are required; OCR retry and throughput settings are optional. Docker Compose
configures Redis database 1 as the shared cache for the app and worker. Without
cache configuration, Flask-Caching uses `NullCache` and each request to the
`/languages` endpoint re-discovers installed languages.

### Environment variables

| Environment variable | Purpose | Example |
| -------------------- | ------- | ------- |
| `OMP_THREAD_LIMIT` | Limit the number of OpenMP threads used by Tesseract (may improve performance if running multiple concurrent jobs on one worker) | `1` |
| `QUIABO_CELERY__broker_url` | Connection URL for the Celery broker (e.g. Redis) | `redis://redis:6379` |
| `QUIABO_CELERY__result_backend` | SQLAlchemy connection URL for the Celery result backend (e.g. Postgres) | `db+postgresql://postgres:postgres@db:5432/quiabo` |
| `QUIABO_OCR_MAX_RETRIES` | Maximum number of retries per OCR job (default: `3`) | `5` |
| `QUIABO_OCR_RETRY_BACKOFF` | Initial retry delay in seconds (default: `30`) | `60` |
| `QUIABO_OCR_THROUGHPUT_BYTES_PER_SECOND` | Estimated OCR processing throughput in bytes per second per worker (default: `500000`) | `100000` |
| `QUIABO_CACHE_PREFIX` | Flask-Caching key prefix | `quiabo:cache:` |
| `QUIABO_CACHE_TYPE` | Flask-Caching backend | `RedisCache` |
| `QUIABO_CACHE_REDIS_URL` | Shared Redis cache URL for app and workers | `redis://redis:6379/1` |

OCR jobs retry transient errors using exponential backoff. By default, jobs are retried up to three times, with delays of 30, 60, and 120 seconds. Permanent errors, such as permission failures or invalid input, are not retried.

## Tesseract Language Support

`GET /languages` returns the language codes installed on the Tesseract worker as
`{"languages": ["eng", "osd"]}`. When configured, the result is cached without expiry.
Use `GET /languages?refresh=true` to retrieve a fresh list from a worker and
update the cache. A cache miss or refresh waits up to 30 seconds for the worker
result.

Send `languages` to `POST /jobs` as a JSON array with one Tesseract language
code per entry, for example `["eng", "fra"]`. Blank entries, non-string entries,
and entries containing `+` return HTTP 422 before the job is queued.

The worker assigned to the job checks its own Tesseract installation for the
requested languages before running OCR.

- If all requested languages are installed, OCR proceeds normally.
- If only some are installed, the worker logs a `WARNING` listing the missing
  codes and passes the full list to Tesseract. Tesseract can report missing or
  invalid codes and continue OCR with the requested language packs it can load.
- If none are installed, the worker logs an `ERROR` and fails the task without
  running OCR. `GET /jobs/<job_id>` reports `FAILURE` with the reason in `result`.

## OCR Job Estimation

Successful job submissions (`POST /jobs`) return `submitted_at` and
`estimated_processing_seconds`. The legacy `estimated_completion_at` is the
submission timestamp plus the processing estimate and excludes queue wait.
`GET /jobs/{job_id}` also returns `started_at` once a worker enters the task.
The first start stays fixed across Celery retries. Timestamps are ISO 8601 UTC.
Use a shared Redis cache for this metadata, which expires after seven days.

The estimated processing duration is calculated by dividing the total size in bytes of the images referenced in the input filelist by the configured OCR throughput.

The estimate assumes that all workers process images at the same rate and does not account for queue wait times. It is an estimate rather than a guaranteed completion time.

The default throughput is 500,000 bytes per second per worker. This value can be adjusted using the `QUIABO_OCR_THROUGHPUT_BYTES_PER_SECOND` environment variable based on observed OCR performance in the deployment environment.

## Performance Logging

Quiabo creates JSON logs for OCR jobs, including performance metrics and error information. These logs can be collected by AWS CloudWatch to monitor OCR processing across multiple Celery workers.

Each OCR task attempt creates an `ocr_job_finished` event with the following fields:

| Field | Description |
| --- | --- |
| `job_id` | Celery task ID |
| `correlation_id` | Optional identifier supplied by the calling application |
| `event` | Event name (`ocr_job_finished`) |
| `status` | Job outcome (`success`, `failure` or `retry`) |
| `duration_seconds` | Total task execution time, including validation, OCR, and post-processing |
| `tesseract_seconds` | Time spent running Tesseract |
| `queue_wait_seconds` | Time between job submission and worker execution |
| `image_count` | Number of images in the input filelist |
| `languages` | OCR languages requested |
| `worker_hostname` | Celery worker hostname |
| `error_type` | Exception class name on failure or retry; otherwise `null` |

The `queue_wait_seconds` metric is calculated using a UTC timestamp attached when the job is submitted. If the timestamp is missing or invalid, the metric is `null` and OCR processing continues normally.

Performance metrics are emitted for successful, failed and retried tasks. These structured events can be queried and aggregated in CloudWatch Logs Insights to analyze processing times, queue delays, worker activity, and failures.

## Healthcheck

Quiabo provides a `/health` endpoint that checks the availability of the application and its dependencies:

- `default`: Confirms the application is running.
- `redis_broker`: Checks connectivity to the Celery message broker.
- `postgres`: Checks connectivity to the PostgreSQL Celery result backend.
- `tesseract`: Confirms the Tesseract executable is available and can be executed.

Each healthcheck returns a message and a boolean indicating whether the check was successful.

The endpoint returns HTTP 200 (OK) when all checks succeed, or HTTP 503 (Service Unavailable) when one or more checks fail. All checks are performed regardless of individual failures.

The Redis cache is not included in the healthcheck because it is an optional service.

To check the health of a locally running instance:

```bash
curl -i http://localhost:8000/health
```
