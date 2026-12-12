"""Minimal Paystack REST client. The secret key stays on the server; nothing here trusts the browser."""

import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings

logger = logging.getLogger(__name__)

BASE_URL = "https://api.paystack.co"
TIMEOUT_SECONDS = 20


class PaystackError(Exception):
    """Paystack couldn't be reached or refused the request. The message is safe to log, not to show."""


def is_configured() -> bool:
    return bool(getattr(settings, "PAYSTACK_SECRET_KEY", ""))


def _request(method: str, path: str, body: dict | None = None) -> dict:
    if not is_configured():
        raise PaystackError("PAYSTACK_SECRET_KEY is not set")
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(  # noqa: S310 - fixed https base URL
        f"{BASE_URL}/{path.lstrip('/')}",
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}",
            "Content-Type": "application/json",
            "Cache-Control": "no-cache",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
            payload = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode())
        except ValueError:
            payload = {}
        raise PaystackError(f"{path}: HTTP {exc.code} {payload.get('message', '')}".strip()) from exc
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise PaystackError(f"{path}: {exc}") from exc
    if not payload.get("status"):
        raise PaystackError(f"{path}: {payload.get('message', 'request refused')}")
    return payload.get("data") or {}


def initialize(
    *, email: str, amount_subunits: int, currency: str, reference: str, callback_url: str, metadata: dict
) -> dict:
    """Start a checkout. Returns Paystack's data, including ``authorization_url``."""
    return _request(
        "POST",
        "transaction/initialize",
        {
            "email": email,
            "amount": amount_subunits,
            "currency": currency,
            "reference": reference,
            "callback_url": callback_url,
            "metadata": metadata,
        },
    )


def verify(reference: str) -> dict:
    """Ask Paystack what really happened to a transaction."""
    return _request("GET", f"transaction/verify/{urllib.parse.quote(reference, safe='')}")


def refund(*, transaction_reference: str, amount_subunits: int, reason: str) -> dict:
    return _request(
        "POST",
        "refund",
        {"transaction": transaction_reference, "amount": amount_subunits, "merchant_note": reason[:255]},
    )


def signature_is_valid(raw_body: bytes, signature: str) -> bool:
    """Webhook check: HMAC-SHA512 of the raw request body with the secret key."""
    if not is_configured() or not signature:
        return False
    expected = hmac.new(settings.PAYSTACK_SECRET_KEY.encode(), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, signature)
