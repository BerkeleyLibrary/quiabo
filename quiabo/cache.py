"""Flask-Caching extension module to avoid circular imports."""

from flask_caching import Cache

cache = Cache()
LANGUAGES_CACHE_KEY = "tesseract_languages"
