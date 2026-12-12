"""Production. Requires DJANGO_SECRET_KEY, DJANGO_ALLOWED_HOSTS and DATABASE_URL."""

from .base import *  # noqa: F403
from .base import env

if not env("DATABASE_URL", ""):
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured("DATABASE_URL must be set in production")

DEBUG = False

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True
SECURE_REDIRECT_EXEMPT = [r"^healthz$"]  # platform health checks hit plain HTTP internally
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = int(env("SECURE_HSTS_SECONDS", "3600"))  # raise to 31536000 once stable
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = False

# HSTS preload is a long-term, hard-to-undo commitment; opt in deliberately later.
SILENCED_SYSTEM_CHECKS = ["security.W021"]
