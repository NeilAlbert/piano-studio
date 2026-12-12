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

# Outgoing email. EMAIL_PROVIDER: "brevo" (recommended, API key), "smtp", or unset (emails go to the log).
EMAIL_PROVIDER = env("EMAIL_PROVIDER", "").lower()
if EMAIL_PROVIDER == "brevo":
    INSTALLED_APPS = [*INSTALLED_APPS, "anymail"]  # noqa: F405
    EMAIL_BACKEND = "anymail.backends.brevo.EmailBackend"
    ANYMAIL = {"BREVO_API_KEY": env("BREVO_API_KEY")}
elif EMAIL_PROVIDER == "smtp":
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_HOST = env("EMAIL_HOST")
    EMAIL_PORT = int(env("EMAIL_PORT", "587"))
    EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
    EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
    EMAIL_USE_TLS = env("EMAIL_USE_TLS", "true").lower() == "true"
else:
    # No provider yet: emails are written to the service log so sign-ups can still be verified by hand.
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
EMAIL_TIMEOUT = 20
