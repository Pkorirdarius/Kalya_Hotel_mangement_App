"""Domain-level tests for the payment state machine, refunds and audit trail."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from apps.bookings.models import Booking, BookingStatus
from apps.common.models import AuditLog
from apps.payments.admin import PaymentAdmin, PaymentEventAdmin, RefundAdmin
from apps.payments.models import Payment, PaymentEvent, PaymentWebhookEvent, Refund
from apps.payments.refunds import (
    RefundError,
    available_for_refund,
    create_refund,
    request_provider_refund,
    settle_refund,
)
from apps.payments.transitions import IllegalTransition, transition

pytestmark = pytest.mark.django_db


def _payment(**overrides):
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


def test_transition_is_idempotent_and_audited():
    payment = _payment()
    first = transition(payment, Payment.Status.SUCCEEDED, reason="Paid")
    assert first.changed is True
    assert first.payment.status == Payment.Status.SUCCEEDED

    duplicate = transition(first.payment, Payment.Status.SUCCEEDED, reason="Paid again")
    assert duplicate.changed is False
    assert PaymentEvent.objects.filter(
        payment=payment, event_type=PaymentEvent.EventType.STATUS_TRANSITION
    ).count() == 1
    assert AuditLog.objects.filter(action="payment.succeeded").count() == 1

    with pytest.raises(IllegalTransition):
        transition(first.payment, Payment.Status.PENDING, reason="Not allowed")
    payment.refresh_from_db()
    assert payment.status == Payment.Status.SUCCEEDED


def test_provider_reference_is_unique_per_provider():
    _payment(provider_reference="MPESA-RECEIPT-1")
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            _payment(provider_reference="MPESA-RECEIPT-1")

    # A different provider may legitimately use the same textual reference.
    other = _payment(
        provider=Payment.Provider.CARD, provider_reference="MPESA-RECEIPT-1"
    )
    assert other.pk


def test_public_id_is_an_unguessable_uuid():
    first = _payment()
    second = _payment()
    assert first.public_id != second.public_id
    assert isinstance(first.public_id, uuid.UUID)


def test_full_refund_moves_payment_to_refunded():
    payment = _payment(status=Payment.Status.SUCCEEDED)
    refund = create_refund(payment=payment, reason="Guest cancelled")
    assert refund.status == Refund.Status.PENDING
    assert available_for_refund(payment) == Decimal("0")

    settle_refund(refund, provider_reference="REF-1")
    payment.refresh_from_db()
    assert payment.status == Payment.Status.REFUNDED
    assert payment.refunded_at is not None
    assert Refund.objects.get(pk=refund.pk).status == Refund.Status.SUCCEEDED
    assert PaymentEvent.objects.filter(
        payment=payment, event_type=PaymentEvent.EventType.REFUND
    ).count() >= 2


def test_partial_refunds_are_calculated_and_reject_over_refunds():
    payment = _payment(status=Payment.Status.SUCCEEDED)
    first = create_refund(payment=payment, amount=Decimal("400"), reason="No-show")
    settle_refund(first)
    payment.refresh_from_db()
    assert payment.status == Payment.Status.PARTIALLY_REFUNDED
    assert available_for_refund(payment) == Decimal("600")

    with pytest.raises(RefundError):
        create_refund(payment=payment, amount=Decimal("700"), reason="Too much")

    second = create_refund(payment=payment, amount=Decimal("600"), reason="Balance")
    settle_refund(second)
    payment.refresh_from_db()
    assert payment.status == Payment.Status.REFUNDED


def test_manual_refund_queue_does_not_mark_money_returned():
    payment = _payment(status=Payment.Status.SUCCEEDED)
    refund = create_refund(payment=payment, reason="Bank statement review")
    refund = request_provider_refund(refund)
    assert refund.status == Refund.Status.PENDING
    payment.refresh_from_db()
    assert payment.status == Payment.Status.SUCCEEDED
    assert PaymentEvent.objects.filter(
        payment=payment,
        event_type=PaymentEvent.EventType.REFUND,
        reason__contains="manual settlement",
    ).exists()


def test_amount_mismatch_is_flagged_and_never_confirms_a_booking(
    api, booking_payload
):
    booking_reference = api.post(
        "/api/v1/bookings/", booking_payload, format="json"
    ).json()["booking"]["reference"]
    initiated = api.post(
        f"/api/v1/payments/bookings/{booking_reference}/",
        {
            "method": "mpesa",
            "phone": "0712345678",
            "email": "amina@example.com",
        },
        format="json",
    )
    assert initiated.status_code == 201
    checkout_id = initiated.json()["payment"]["checkout_request_id"]

    callback = {
        "Body": {
            "stkCallback": {
                "CheckoutRequestID": checkout_id,
                "ResultCode": 0,
                "CallbackMetadata": {
                    "Item": [
                        {"Name": "Amount", "Value": 1},
                        {"Name": "MpesaReceiptNumber", "Value": "BAD123"},
                    ]
                },
            }
        }
    }
    response = api.post("/api/v1/payments/webhooks/mpesa/", callback, format="json")
    assert response.status_code == 200

    payment = Payment.objects.get(reference=initiated.json()["payment"]["reference"])
    assert payment.status == Payment.Status.PENDING
    assert payment.requires_review is True
    assert Booking.objects.get(reference=booking_reference).status == BookingStatus.PENDING_PAYMENT
    assert PaymentEvent.objects.filter(
        payment=payment, event_type=PaymentEvent.EventType.SECURITY_EVENT
    ).exists()


def test_callback_payload_secrets_are_stripped(api, booking_payload):
    booking_reference = api.post(
        "/api/v1/bookings/", booking_payload, format="json"
    ).json()["booking"]["reference"]
    initiated = api.post(
        f"/api/v1/payments/bookings/{booking_reference}/",
        {"method": "mpesa", "phone": "0712345678", "email": "amina@example.com"},
        format="json",
    )
    payload = {
        "access_token": "do-not-store-me",
        "Body": {
            "stkCallback": {
                "CheckoutRequestID": initiated.json()["payment"]["checkout_request_id"],
                "ResultCode": 1032,
            }
        },
    }
    api.post("/api/v1/payments/webhooks/mpesa/", payload, format="json")
    stored = PaymentWebhookEvent.objects.get()
    assert "do-not-store-me" not in str(stored.payload)
    assert stored.payload["access_token"] == "***"


def test_disabled_payment_method_cannot_be_initiated(api, booking_payload, settings):
    settings.PAYMENTS_MPESA_ENABLED = False
    booking_reference = api.post(
        "/api/v1/bookings/", booking_payload, format="json"
    ).json()["booking"]["reference"]
    response = api.post(
        f"/api/v1/payments/bookings/{booking_reference}/",
        {"method": "mpesa", "phone": "0712345678", "email": "amina@example.com"},
        format="json",
    )
    assert response.status_code == 400
    assert Payment.objects.count() == 0


@pytest.mark.parametrize(
    "model, admin_class",
    [
        (Payment, PaymentAdmin),
        (Refund, RefundAdmin),
        (PaymentEvent, PaymentEventAdmin),
    ],
)
def test_financial_admin_records_are_read_only(model, admin_class):
    site_admin = admin_class(model, None)
    request = None
    assert site_admin.has_add_permission(request) is False
    assert site_admin.has_change_permission(request) is False
    assert site_admin.has_delete_permission(request) is False
