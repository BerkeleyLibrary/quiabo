"""Report the Tesseract languages available on a worker."""

from celery.exceptions import BackendError, OperationalError
from celery.exceptions import TimeoutError as CeleryTimeoutError
from flask import Blueprint, current_app, request
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from quiabo.cache import LANGUAGES_CACHE_KEY, cache
from quiabo.tasks import LanguageDiscoveryError, get_installed_tesseract_languages

bp = Blueprint("languages", __name__, url_prefix="/languages")


@bp.get("")
def languages() -> tuple[dict[str, str], int] | dict[str, list[str]]:
    """Return cached languages, asking a worker when absent or refreshed.

    Set the ``refresh`` query parameter to ``true`` to invalidate the cached
    list and retrieve the installed languages from a worker.

    :return: A language list, or an error message with an HTTP status code.
    :rtype: tuple[dict[str, str], int] | dict[str, list[str]]
    """
    try:
        if request.args.get("refresh", "").lower() == "true":
            cache.delete(LANGUAGES_CACHE_KEY)
            installed = None
        else:
            installed = cache.get(LANGUAGES_CACHE_KEY)

        if installed is None:
            result = get_installed_tesseract_languages.apply_async()
            installed = result.get(timeout=30)

        return {"languages": installed}
    except CeleryTimeoutError as error:
        current_app.logger.error(
            "Timed out retrieving Tesseract languages: %s",
            error,
        )
        return {"error": "Timed out retrieving Tesseract languages"}, 504
    except (
        RedisError,
        OperationalError,
        SQLAlchemyError,
        BackendError,
        LanguageDiscoveryError,
    ) as error:
        current_app.logger.error(
            "Unable to retrieve Tesseract languages: %s",
            error,
        )
        return {"error": "Unable to retrieve Tesseract languages"}, 503
