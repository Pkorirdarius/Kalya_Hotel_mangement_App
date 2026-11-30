"""Card refund guardrails: server-computed policy and explicit API opt-in."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from decimal import Decimal

import pytest
from django.conf import settings
from django.utils import timezone

from apps.payments import refunds as refunds_module
from apps.payments.models import Payment, PaymentEvent, Refund
from apps.payments.providers.base import RefundResult
from apps.payments.refunds import (
    cancellation_refund_amount,
    create_refund,
    request_provider_refund,
)
from apps.payments.services import complete_payment

pytestmark = pytest.mark.django_db


def _settled_card_payment(api, booking_payload):
    response = api.post("/api/v1/bookings/", booking_payload, format="json")
    assert response.status_code == 201, response.content
    reference = response.json()["booking"]["reference"]
    initiated = api.post(
        f"/api/v1/payments/bookings/{reference}/",
        {"method": "card", "email": "amina@example.com"},
        format="json",
    )
    assert initiated.status_code == 201, initiated.content
    payment = Payment.objects.get(reference=initiated.json()["payment"]["reference"])
    complete_payment(payment=payment, success=True, provider_reference="TRACK-REFUND")
    payment.refresh_from_db()
    return payment


def _checkin_at(checkin) -> datetime:
    value = datetime.combine(checkin, time.min)
    return timezone.make_aware(value) if settings.USE_TZ else value


def test_cancellation_policy_uses_the_full_amount_before_the_24_hour_cutoff(
    api, booking_payload
):
    payment = _settled_card_payment(api, booking_payload)
    checkin_at = _checkin_at(payment.booking.checkin)

    amount = cancellation_refund_amount(
        payment, checkin=payment.booking.checkin, now=checkin_at - timedelta(hours=48)
    )

    assert amount == Decimal(str(payment.amount))


def test_cancellation_policy_halves_the_amount_inside_the_24_hour_window(
    api, booking_payload
):
    payment = _settled_card_payment(api, booking_payload)
    checkin_at = _checkin_at(payment.booking.checkin)

    amount = cancellation_refund_amount(
        payment, checkin=payment.booking.checkin, now=checkin_at - timedelta(hours=12)
    )

    assert amount == (Decimal(str(payment.amount)) / 2).quantize(Decimal("0.01"))


def test_cancellation_policy_pays_nothing_after_checkin_or_without_contact(
    api, booking_payload
):
    payment = _settled_card_payment(api, booking_payload)
    checkin_at = _checkin_at(payment.booking.checkin)

    after = cancellation_refund_amount(
        payment, checkin=payment.booking.checkin, now=checkin_at + timedelta(hours=1)
    )
    silent = cancellation_refund_amount(
        payment,
        checkin=payment.booking.checkin,
        now=checkin_at - timedelta(hours=48),
        communicated=False,
    )

    assert after == Decimal("0.00")
    assert silent == Decimal("0.00")


def test_card_refunds_stay_in_finance_queue_until_explicitly_opted_in(
    api, booking_payload, settings, monkeypatch
):
    payment = _settled_card_payment(api, booking_payload)
    refund = create_refund(payment=payment, reason="Guest cancelled")
    settings.CARD_GATEWAY = "stub"
    settings.CARD_REFUNDS_VIA_API = False

    def _unexpected_provider(_method):
        raise AssertionError("The card refund API must not be called by default")

    monkeypatch.setattr(refunds_module, "get_provider", _unexpected_provider)

    result = request_provider_refund(refund)

    assert result.status == Refund.Status.PENDING
    assert payment.events.filter(
        event_type=PaymentEvent.EventType.REFUND,
        reason__contains="requires manual settlement",
    ).exists()


def test_opted_in_card_refund_settles_only_on_provider_confirmation(
    api, booking_payload, settings, monkeypatch
):
    payment = _settled_card_payment(api, booking_payload)
    refund = create_refund(payment=payment, reason="Guest cancelled")
    settings.CARD_GATEWAY = "pesapal"
    settings.CARD_REFUNDS_VIA_API = True

    class RefundProvider:
        def refund(self, **_kwargs):
            return RefundResult(
                ok=True,
                status="succeeded",
                provider_reference="REFUND-PROV-1",
            )

    monkeypatch.setattr(refunds_module, "get_provider", lambda _: RefundProvider())

    result = request_provider_refund(refund)

    assert result.status == Refund.Status.SUCCEEDED
    assert result.provider_reference == "REFUND-PROV-1"
    payment.refresh_from_db()
    assert payment.status == Payment.Status.REFUNDED


def test_provider_outage_keeps_the_refund_pending_for_finance(
    api, booking_payload, settings, monkeypatch
):
    payment = _settled_card_payment(api, booking_payload)
    refund = create_refund(payment=payment, reason="Guest cancelled")
    settings.CARD_GATEWAY = "pesapal"
    settings.CARD_REFUNDS_VIA_API = True

    class BrokenProvider:
        def refund(self, **_kwargs):
            raise RuntimeError("gateway down")

    monkeypatch.setattr(refunds_module, "get_provider", lambda _: BrokenProvider())

    result = request_provider_refund(refund)

    assert result.status == Refund.Status.PENDING
    assert Refund.objects.filter(pk=refund.pk).exists()
    assert payment.events.filter(
        event_type=PaymentEvent.EventType.REFUND,
        reason__contains="Provider refund error (RuntimeError)",
    ).exists()
