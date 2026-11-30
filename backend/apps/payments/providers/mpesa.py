from __future__ import annotations

import base64
import logging
from datetime import datetime

import requests
from django.conf import settings

from apps.common.utils import hotel_tz

from .base import BaseProvider, PaymentProviderError, ProviderResult

logger = logging.getLogger(__name__)

RESULT_MESSAGES = {
    "1": "There were insufficient funds in the M-Pesa account.",
    "1032": "The payment was cancelled on your phone.",
    "1037": "The M-Pesa request timed out. Please try again.",
    "2001": "The M-Pesa PIN was entered incorrectly.",
}


class MpesaDarajaProvider(BaseProvider):
    code = "mpesa"
    label = "M-Pesa"

    def _token(self) -> str:
        response = requests.get(
            f"{settings.MPESA_BASE_URL}/oauth/v1/generate",
            params={"grant_type": "client_credentials"},
            auth=(settings.MPESA_CONSUMER_KEY, settings.MPESA_CONSUMER_SECRET),
            timeout=15,
        )
        if response.status_code != 200:
            raise PaymentProviderError("M-Pesa authentication failed.")
        return response.json()["access_token"]

    def initiate(self, *, payment, phone: str = "") -> ProviderResult:
        amount = int(payment.amount)
        if settings.MPESA_C2B_ENABLED:
            # C2B has no checkout ID; the paybill reference must identify this
            # exact Payment. Daraja allows 12 characters, which is exactly the
            # length of our PAY-XXXXXXXX reference.
            account_reference = payment.reference[:12]
        else:
            account_reference = settings.MPESA_ACCOUNT_REFERENCE or payment.reference
        if settings.MPESA_SIMULATE and settings.PAYMENT_SIMULATION_ALLOWED:
            checkout_id = f"SIM-{payment.reference}"
            return ProviderResult(
                ok=True,
                status="pending",
                provider_reference=checkout_id,
                checkout_request_id=checkout_id,
                message=(
                    "Sandbox M-Pesa request created. Complete it from the waiting "
                    "screen in development."
                ),
                raw_request={"simulated": True, "phone": phone, "amount": amount},
                raw_response={"CheckoutRequestID": checkout_id},
                sandbox=True,
            )

        if not (
            settings.MPESA_CONSUMER_KEY
            and settings.MPESA_CONSUMER_SECRET
            and settings.MPESA_SHORTCODE
            and settings.MPESA_PASSKEY
        ):
            raise PaymentProviderError(
                "M-Pesa is not configured. Set the Daraja credentials."
            )

        timestamp = datetime.now(hotel_tz()).strftime("%Y%m%d%H%M%S")
        password = base64.b64encode(
            f"{settings.MPESA_SHORTCODE}{settings.MPESA_PASSKEY}{timestamp}".encode()
        ).decode()
        payload = {
            "BusinessShortCode": settings.MPESA_SHORTCODE,
            "Password": password,
            "Timestamp": timestamp,
            "TransactionType": settings.MPESA_TRANSACTION_TYPE,
            "Amount": amount,
            "PartyA": phone,
            "PartyB": settings.MPESA_SHORTCODE,
            "PhoneNumber": phone,
            "CallBackURL": settings.MPESA_CALLBACK_URL,
            "AccountReference": account_reference[:12],
            "TransactionDesc": f"{settings.HOTEL['NAME']} booking"[:40],
        }
        try:
            token = self._token()
            response = requests.post(
                f"{settings.MPESA_BASE_URL}/mpesa/stkpush/v1/processrequest",
                json=payload,
                headers={"Authorization": f"Bearer {token}"},
                timeout=20,
            )
        except requests.RequestException as exc:
            logger.warning("M-Pesa STK request failed: %s", type(exc).__name__)
            return ProviderResult(
                ok=False,
                status="failed",
                failure_code="network",
                failure_message="Could not reach M-Pesa. Please try again.",
                raw_request=payload,
            )

        body = response.json() if response.content else {}
        if response.status_code >= 400 or body.get("ResponseCode") not in (
            "0",
            0,
            None,
        ):
            return ProviderResult(
                ok=False,
                status="failed",
                failure_code=str(body.get("errorCode") or body.get("ResponseCode") or ""),
                failure_message=(
                    body.get("errorMessage")
                    or body.get("ResponseDescription")
                    or "M-Pesa rejected the request."
                ),
                raw_request=payload,
                raw_response=body,
            )

        return ProviderResult(
            ok=True,
            status="pending",
            provider_reference=body.get("CheckoutRequestID", ""),
            checkout_request_id=body.get("CheckoutRequestID", ""),
            merchant_request_id=body.get("MerchantRequestID", ""),
            message=body.get("CustomerMessage", "Check your phone to enter your PIN."),
            raw_request=payload,
            raw_response=body,
        )

    @staticmethod
    def _callback_metadata(body: dict) -> dict:
        items = (
            body.get("CallbackMetadata", {}).get("Item", [])
            if isinstance(body.get("CallbackMetadata"), dict)
            else []
        )
        return {
            item.get("Name"): item.get("Value")
            for item in items
            if isinstance(item, dict)
        }

    def query_status(self, *, payment) -> ProviderResult:
        """STK Query fallback for a request whose callback never arrived."""

        checkout_id = payment.checkout_request_id
        if not checkout_id:
            return ProviderResult(
                ok=False,
                status="error",
                failure_code="missing_checkout_request",
                failure_message="This payment has no STK request to query.",
            )

        if settings.MPESA_SIMULATE and settings.PAYMENT_SIMULATION_ALLOWED:
            # Test/dev must never call Daraja. The sandbox UI completes these
            # payments explicitly, so a query simply reports a pending request.
            return ProviderResult(
                ok=True,
                status="pending",
                provider_reference=checkout_id,
                checkout_request_id=checkout_id,
                message="Sandbox STK request is still pending.",
                raw_response={"CheckoutRequestID": checkout_id, "simulated": True},
                sandbox=True,
            )

        if not (
            settings.MPESA_CONSUMER_KEY
            and settings.MPESA_CONSUMER_SECRET
            and settings.MPESA_SHORTCODE
            and settings.MPESA_PASSKEY
        ):
            raise PaymentProviderError(
                "M-Pesa is not configured. Set the Daraja credentials."
            )

        timestamp = datetime.now(hotel_tz()).strftime("%Y%m%d%H%M%S")
        password = base64.b64encode(
            f"{settings.MPESA_SHORTCODE}{settings.MPESA_PASSKEY}{timestamp}".encode()
        ).decode()
        payload = {
            "BusinessShortCode": settings.MPESA_SHORTCODE,
            "Password": password,
            "Timestamp": timestamp,
            "CheckoutRequestID": checkout_id,
        }
        try:
            token = self._token()
            response = requests.post(
                f"{settings.MPESA_BASE_URL}/mpesa/stkquery/v1/query",
                json=payload,
                headers={"Authorization": f"Bearer {token}"},
                timeout=20,
            )
        except requests.RequestException as exc:
            logger.warning("M-Pesa STK query failed: %s", type(exc).__name__)
            return ProviderResult(
                ok=False,
                status="error",
                failure_code="network",
                failure_message="Could not reach M-Pesa. The query will be retried.",
                raw_request=payload,
            )

        body = response.json() if response.content else {}
        if response.status_code >= 400:
            return ProviderResult(
                ok=False,
                status="error",
                failure_code=str(body.get("errorCode") or response.status_code),
                failure_message=body.get("errorMessage") or "M-Pesa query was rejected.",
                raw_request=payload,
                raw_response=body,
            )

        result_code = str(body.get("ResultCode", "")).strip()
        metadata = self._callback_metadata(body)
        common = {
            "checkout_request_id": checkout_id,
            "merchant_request_id": str(body.get("MerchantRequestID", "")),
            "provider_reference": str(metadata.get("MpesaReceiptNumber", "")),
            "amount": str(metadata.get("Amount", "")),
            "phone": str(metadata.get("PhoneNumber", "")),
            "raw_request": payload,
            "raw_response": body,
        }
        if result_code == "0":
            return ProviderResult(
                ok=True,
                status="succeeded",
                message="M-Pesa confirmed a successful payment.",
                **common,
            )
        if result_code in RESULT_MESSAGES:
            return ProviderResult(
                ok=False,
                status="failed",
                failure_code=result_code,
                failure_message=RESULT_MESSAGES[result_code],
                **common,
            )
        # A non-zero code not in the map means Daraja is still processing; the
        # fallback job will query again on the next run.
        return ProviderResult(
            ok=True,
            status="pending",
            message=str(body.get("ResultDesc") or "M-Pesa is still processing."),
            **common,
        )
