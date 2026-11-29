"""Minimal Razorpay client over httpx (the official SDK pulls in requests and
adds nothing we need). Docs: https://razorpay.com/docs/api/"""
import hashlib
import hmac
from decimal import Decimal

import httpx

from src.core.circuit_breaker import CircuitBreaker, CircuitOpenError
from src.core.config import settings
from src.core.exceptions import InternalInvariantError, ServiceUnavailableException

TIMEOUT = httpx.Timeout(10.0)
# 5 failures within a minute: stop calling Razorpay for 30 s.
RAZORPAY_CIRCUIT = CircuitBreaker("razorpay", threshold=5, window=60, cooldown=30)


def to_subunits(amount: Decimal) -> int:
    """Razorpay amounts are integers in the smallest unit (paise for INR)."""
    return int((amount * 100).to_integral_exact())


def _hmac_hex(secret: str, message: bytes) -> str:
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def payment_signature_is_valid(order_id: str, payment_id: str, signature: str) -> bool:
    """The signature Checkout hands the browser after a successful payment."""
    expected = _hmac_hex(
        settings.RAZORPAY_KEY_SECRET.get_secret_value(),
        f"{order_id}|{payment_id}".encode())
    return hmac.compare_digest(expected, signature)


def webhook_signature_is_valid(raw_body: bytes, signature: str) -> bool:
    expected = _hmac_hex(
        settings.RAZORPAY_WEBHOOK_SECRET.get_secret_value(), raw_body)
    return hmac.compare_digest(expected, signature)


class RazorpayClient:
    @staticmethod
    def _request(method: str, path: str, json: dict | None = None) -> dict:
        def send() -> httpx.Response:
            response = httpx.request(
                method,
                f"{settings.RAZORPAY_API_URL}{path}",
                json=json,
                auth=(settings.RAZORPAY_KEY_ID,
                      settings.RAZORPAY_KEY_SECRET.get_secret_value()),
                timeout=TIMEOUT,
            )
            if response.status_code >= 500:  # their outage; a 4xx is our bad request
                response.raise_for_status()
            return response

        try:
            response = RAZORPAY_CIRCUIT.call(send)
            response.raise_for_status()
        except CircuitOpenError:
            raise ServiceUnavailableException(
                "Payments are temporarily unavailable. Please try again in a minute.") from None
        except httpx.HTTPError as e:
            # Response bodies can echo request data; keep only the status.
            status = getattr(getattr(e, "response", None), "status_code", None)
            raise InternalInvariantError(
                f"Razorpay {method} {path} failed (status {status}).") from e
        return response.json()

    @classmethod
    def create_order(cls, amount: Decimal, currency: str, receipt: str,
                     notes: dict[str, str]) -> dict:
        return cls._request("POST", "/orders", {
            "amount": to_subunits(amount), "currency": currency,
            "receipt": receipt, "notes": notes,
        })

    @classmethod
    def fetch_payment(cls, payment_id: str) -> dict:
        return cls._request("GET", f"/payments/{payment_id}")

    @classmethod
    def capture_payment(cls, payment_id: str, amount: Decimal, currency: str) -> dict:
        return cls._request("POST", f"/payments/{payment_id}/capture", {
            "amount": to_subunits(amount), "currency": currency})

    @classmethod
    def refund_payment(cls, payment_id: str) -> dict:
        return cls._request("POST", f"/payments/{payment_id}/refund", {})
