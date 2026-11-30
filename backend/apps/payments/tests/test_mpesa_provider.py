"""Daraja adapter tests: STK Push and STK Query with mocked HTTP only.

No test in this module may reach Safaricom. The provider is exercised with a
fake ``requests`` module so request shape, error mapping and sandbox behaviour
are verified without credentials or network access.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import requests

from apps.payments.models import Payment
from apps.payments.providers import mpesa as provider_module
from apps.payments.providers.base import PaymentProviderError
from apps.payments.providers.mpesa import MpesaDarajaProvider

pytestmark = pytest.mark.django_db


class _Response:
    def __init__(self, status_code: int, body: dict | None = None):
        self.status_code = status_code
        self._body = body or {}
        self.content = b"{}" if body is not None else b""

    def json(self) -> dict:
        return self._body


def _payment(**overrides) -> Payment:
    defaults = {
        "reference": f"PAY-{uuid.uuid4().hex[:8].upper()}",
        "purpose": Payment.Purpose.ROOM_BOOKING,
        "amount": Decimal("1000.00"),
        "currency": "KES",
        "provider": Payment.Provider.MPESA,
        "status": Payment.Status.PENDING,
    }
    defaults.update(overrides)
    return Payment.objects.create(**defaults)


def _token_response() -> _Response:
    return _Response(200, {"access_token": "test-token"})


def _configure(settings) -> None:
    settings.MPESA_SIMULATE = False
    settings.PAYMENT_SIMULATION_ALLOWED = False
    settings.MPESA_BASE_URL = "https://sandbox.example"
    settings.MPESA_CONSUMER_KEY = "test-consumer"
    settings.MPESA_CONSUMER_SECRET = "test-secret"
    settings.MPESA_SHORTCODE = "174379"
    settings.MPESA_PASSKEY = "test-passkey"
    settings.MPESA_CALLBACK_URL = "https://api.example/payments/webhooks/mpesa/"
    settings.MPESA_ACCOUNT_REFERENCE = ""


def _no_network(*args, **kwargs):
    raise AssertionError("Tests must never call the real Daraja API.")


def test_sandbox_stk_push_and_query_never_call_network(settings, monkeypatch):
    settings.MPESA_SIMULATE = True
    settings.PAYMENT_SIMULATION_ALLOWED = True
    monkeypatch.setattr(provider_module.requests, "get", _no_network)
    monkeypatch.setattr(provider_module.requests, "post", _no_network)
    payment = _payment()
    provider = MpesaDarajaProvider()

    initiated = provider.initiate(payment=payment, phone="254712345678")
    assert initiated.ok is True
    assert initiated.sandbox is True
    assert initiated.checkout_request_id == f"SIM-{payment.reference}"
    assert "Sandbox M-Pesa request created" in initiated.message

    payment.checkout_request_id = initiated.checkout_request_id
    queried = provider.query_status(payment=payment)
    assert queried.ok is True
    assert queried.status == "pending"
    assert queried.sandbox is True
    assert queried.raw_response["simulated"] is True


def test_stk_push_sends_server_amount_and_payment_reference(settings, monkeypatch):
    _configure(settings)
    calls = {"get": [], "post": []}

    def fake_get(*args, **kwargs):
        calls["get"].append((args, kwargs))
        return _token_response()

    def fake_post(*args, **kwargs):
        calls["post"].append((args, kwargs))
        return _Response(
            200,
            {
                "CheckoutRequestID": "CHECKOUT-1",
                "MerchantRequestID": "MERCHANT-1",
                "CustomerMessage": "Check your phone.",
            },
        )

    monkeypatch.setattr(provider_module.requests, "get", fake_get)
    monkeypatch.setattr(provider_module.requests, "post", fake_post)
    payment = _payment()

    result = MpesaDarajaProvider().initiate(
        payment=payment, phone="254712345678"
    )

    assert result.ok is True
    assert result.status == "pending"
    assert result.provider_reference == "CHECKOUT-1"
    assert result.checkout_request_id == "CHECKOUT-1"
    assert result.merchant_request_id == "MERCHANT-1"
    assert calls["get"][0][0][0] == "https://sandbox.example/oauth/v1/generate"
    assert calls["get"][0][1]["auth"] == ("test-consumer", "test-secret")
    assert calls["post"][0][0][0].endswith("/stkpush/v1/processrequest")
    assert calls["post"][0][1]["headers"]["Authorization"] == "Bearer test-token"

    sent = calls["post"][0][1]["json"]
    assert sent["Amount"] == 1000
    assert sent["PartyA"] == "254712345678"
    assert sent["PhoneNumber"] == "254712345678"
    assert sent["AccountReference"] == payment.reference[:12]
    assert sent["CallBackURL"] == settings.MPESA_CALLBACK_URL
    assert sent["Password"]  # generated from the server-side passkey


def test_stk_push_uses_payment_reference_for_c2b_account(settings, monkeypatch):
    _configure(settings)
    settings.MPESA_C2B_ENABLED = True
    posted = {}

    def fake_post(*args, **kwargs):
        posted.update(kwargs["json"])
        return _Response(200, {"CheckoutRequestID": "CHECKOUT-C2B"})

    monkeypatch.setattr(provider_module.requests, "get", lambda *a, **k: _token_response())
    monkeypatch.setattr(provider_module.requests, "post", fake_post)
    payment = _payment()

    result = MpesaDarajaProvider().initiate(
        payment=payment, phone="254712345678"
    )

    assert result.ok is True
    assert posted["AccountReference"] == payment.reference[:12]


def test_stk_push_rejects_missing_configuration_without_network(monkeypatch, settings):
    _configure(settings)
    settings.MPESA_PASSKEY = ""
    monkeypatch.setattr(provider_module.requests, "get", _no_network)
    monkeypatch.setattr(provider_module.requests, "post", _no_network)

    with pytest.raises(PaymentProviderError, match="not configured"):
        MpesaDarajaProvider().initiate(payment=_payment(), phone="254712345678")


def test_stk_push_maps_network_and_gateway_errors(settings, monkeypatch):
    _configure(settings)
    provider = MpesaDarajaProvider()

    def network_error(*args, **kwargs):
        raise requests.RequestException("offline")

    monkeypatch.setattr(provider_module.requests, "get", network_error)
    network = provider.initiate(payment=_payment(), phone="254712345678")
    assert network.ok is False
    assert network.status == "failed"
    assert network.failure_code == "network"

    monkeypatch.setattr(provider_module.requests, "get", lambda *a, **k: _token_response())
    monkeypatch.setattr(
        provider_module.requests,
        "post",
        lambda *a, **k: _Response(
            400, {"errorCode": "400.002", "errorMessage": "Bad request"}
        ),
    )
    rejected = provider.initiate(payment=_payment(), phone="254712345678")
    assert rejected.ok is False
    assert rejected.status == "failed"
    assert rejected.failure_code == "400.002"
    assert rejected.failure_message == "Bad request"


def test_stk_query_maps_successful_payment_metadata(settings, monkeypatch):
    _configure(settings)
    monkeypatch.setattr(provider_module.requests, "get", lambda *a, **k: _token_response())
    posted = {}

    def fake_post(*args, **kwargs):
        posted.update(kwargs["json"])
        return _Response(
            200,
            {
                "ResultCode": "0",
                "ResultDesc": "The service request has been accepted.",
                "CallbackMetadata": {
                    "Item": [
                        {"Name": "Amount", "Value": 1000},
                        {"Name": "MpesaReceiptNumber", "Value": "RECEIPT-1"},
                        {"Name": "PhoneNumber", "Value": 254712345678},
                    ]
                },
            },
        )

    monkeypatch.setattr(provider_module.requests, "post", fake_post)
    payment = _payment(checkout_request_id="CHECKOUT-1")

    result = MpesaDarajaProvider().query_status(payment=payment)

    assert result.ok is True
    assert result.status == "succeeded"
    assert result.provider_reference == "RECEIPT-1"
    assert result.amount == "1000"
    assert result.phone == "254712345678"
    assert posted["CheckoutRequestID"] == "CHECKOUT-1"


def test_stk_query_maps_known_failure_codes(settings, monkeypatch):
    _configure(settings)
    monkeypatch.setattr(provider_module.requests, "get", lambda *a, **k: _token_response())
    monkeypatch.setattr(
        provider_module.requests,
        "post",
        lambda *a, **k: _Response(200, {"ResultCode": "1032"}),
    )

    result = MpesaDarajaProvider().query_status(
        payment=_payment(checkout_request_id="CHECKOUT-1")
    )

    assert result.ok is False
    assert result.status == "failed"
    assert result.failure_code == "1032"
    assert "cancelled on your phone" in result.failure_message


def test_stk_query_treats_unknown_nonzero_code_as_pending(settings, monkeypatch):
    _configure(settings)
    monkeypatch.setattr(provider_module.requests, "get", lambda *a, **k: _token_response())
    monkeypatch.setattr(
        provider_module.requests,
        "post",
        lambda *a, **k: _Response(200, {"ResultCode": "9999", "ResultDesc": "Processing"}),
    )

    result = MpesaDarajaProvider().query_status(
        payment=_payment(checkout_request_id="CHECKOUT-1")
    )

    assert result.ok is True
    assert result.status == "pending"
    assert result.message == "Processing"


def test_stk_query_maps_network_and_http_errors(settings, monkeypatch):
    _configure(settings)
    provider = MpesaDarajaProvider()

    def network_error(*args, **kwargs):
        raise requests.RequestException("offline")

    monkeypatch.setattr(provider_module.requests, "get", network_error)
    network = provider.query_status(
        payment=_payment(checkout_request_id="CHECKOUT-1")
    )
    assert network.status == "error"
    assert network.failure_code == "network"

    monkeypatch.setattr(provider_module.requests, "get", lambda *a, **k: _token_response())
    monkeypatch.setattr(
        provider_module.requests,
        "post",
        lambda *a, **k: _Response(500, {"errorMessage": "Gateway down"}),
    )
    http_error = provider.query_status(
        payment=_payment(checkout_request_id="CHECKOUT-1")
    )
    assert http_error.status == "error"
    assert http_error.failure_code == "500"
    assert http_error.failure_message == "Gateway down"


def test_stk_query_requires_checkout_id_and_configuration(monkeypatch, settings):
    _configure(settings)
    monkeypatch.setattr(provider_module.requests, "get", _no_network)
    provider = MpesaDarajaProvider()

    missing = provider.query_status(payment=_payment())
    assert missing.ok is False
    assert missing.failure_code == "missing_checkout_request"

    settings.MPESA_PASSKEY = ""
    with pytest.raises(PaymentProviderError, match="not configured"):
        provider.query_status(payment=_payment(checkout_request_id="CHECKOUT-1"))
