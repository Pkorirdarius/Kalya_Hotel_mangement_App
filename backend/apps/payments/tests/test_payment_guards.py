"""Guardrail tests for the payment state machine, refunds and adapters.

These cover the reject/validation paths that keep callbacks and staff actions
from accidentally moving money. They are behavioural tests: each one asserts a
safe outcome (a clear error, an audit row, or no state change).
"""

from __future__ import annotations

import importlib
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from apps.payments import refunds as refunds_module
from apps.payments.admin import (
    PaymentAdmin,
    PaymentEventAdmin,
    PaymentWebhookEventAdmin,
    RefundAdmin,
)
from apps.payments.models import Payment, PaymentEvent, PaymentWebhookEvent, Refund
from apps.payments.providers.base import BaseProvider, ProviderResult, RefundResult
from apps.payments.providers.registry import ProviderDisabled, get_provider, is_enabled
from apps.payments.refunds import (
    RefundError,
    available_for_refund,
    create_refund,
    fail_refund,
    refunded_total,
    request_provider_refund,
    settle_refund,
)
from apps.payments.serializers import PaymentInitiateSerializer, result_payload
from apps.payments.services import PaymentError, _provider_or_error
from apps.payments.transitions import IllegalTransition, override_payment_amount, transition

pytestmark = pytest.mark.django_db

MIGRATION = importlib.import_module(
    "apps.payments.migrations.0003_paymentevent_refund_payment_public_id_and_more"
)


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


def test_transition_rejects_unknown_statuses_and_money_fields():
    payment = _payment()

    with pytest.raises(IllegalTransition, match="Unknown payment status"):
        transition(payment, "paid_by_magic")

    with pytest.raises(IllegalTransition, match="Fields cannot be changed"):
        transition(
            payment,
            Payment.Status.SUCCEEDED,
            set_fields={"amount": Decimal("1.00")},
        )


def test_transition_rejects_a_reference_owned_by_another_payment():
    _payment(provider_reference="RECEIPT-1")
    other = _payment()

    with pytest.raises(IllegalTransition, match="Another payment already uses"):
        transition(
            other,
            Payment.Status.SUCCEEDED,
            set_fields={"provider_reference": "RECEIPT-1"},
        )

    other.refresh_from_db()
    assert other.status == Payment.Status.PENDING


def test_price_override_rejects_bad_values_and_does_not_audit_a_no_op():
    payment = _payment()

    with pytest.raises(IllegalTransition, match="valid KES amount"):
        override_payment_amount(payment, "not-a-number", reason="Clear reason")
    with pytest.raises(IllegalTransition, match="greater than zero"):
        override_payment_amount(payment, Decimal("0"), reason="Clear reason")
    with pytest.raises(IllegalTransition, match="clear reason"):
        override_payment_amount(payment, Decimal("900"), reason="  ")

    unchanged = override_payment_amount(
        payment, payment.amount, reason="Same amount is not an override"
    )
    assert unchanged.amount == payment.amount
    assert not PaymentEvent.objects.filter(
        payment=payment, event_type=PaymentEvent.EventType.PRICE_OVERRIDE
    ).exists()


def test_refund_amounts_and_reasons_are_validated_server_side():
    payment = _payment(status=Payment.Status.SUCCEEDED)

    assert available_for_refund(_payment()) == Decimal("0")
    with pytest.raises(RefundError, match="valid refund amount"):
        create_refund(payment=payment, amount="not-a-number", reason="Bad amount")
    with pytest.raises(RefundError, match="greater than zero"):
        create_refund(payment=payment, amount=Decimal("0"), reason="Bad amount")
    with pytest.raises(RefundError, match="Only 1000.00 KES is available"):
        create_refund(payment=payment, amount=Decimal("1200"), reason="Too much")
    with pytest.raises(RefundError, match="Give a reason"):
        create_refund(payment=payment, reason="   ")


def test_refund_idempotency_auto_settlement_and_repeat_settle_are_safe():
    payment = _payment(status=Payment.Status.SUCCEEDED)
    first = create_refund(
        payment=payment,
        amount=Decimal("250"),
        reason="Duplicated finance request",
        idempotency_key="refund-key-1",
    )
    duplicate = create_refund(
        payment=payment,
        amount=Decimal("900"),
        reason="Different amount with the same key",
        idempotency_key="refund-key-1",
    )
    assert duplicate.pk == first.pk

    settled = settle_refund(
        first,
        provider_reference="PROV-REF",
        raw_response={"access_token": "do-not-store", "ok": True},
    )
    assert settled.raw_response["access_token"] == "***"
    assert settle_refund(first).pk == settled.pk

    auto = create_refund(
        payment=payment,
        amount=Decimal("750"),
        reason="Finance confirmed immediately",
        auto_settle=True,
    )
    assert auto.status == Refund.Status.SUCCEEDED
    payment.refresh_from_db()
    assert payment.status == Payment.Status.REFUNDED


def test_failed_refund_never_marks_money_returned():
    payment = _payment(status=Payment.Status.SUCCEEDED)
    refund = create_refund(payment=payment, reason="Provider rejected")

    failed = fail_refund(refund, reason="Insufficient gateway balance")

    assert failed.status == Refund.Status.FAILED
    assert "Insufficient gateway balance" in failed.failure_message
    assert refunded_total(payment) == Decimal("0")
    payment.refresh_from_db()
    assert payment.status == Payment.Status.SUCCEEDED
    assert PaymentEvent.objects.filter(
        payment=payment,
        event_type=PaymentEvent.EventType.REFUND,
        reason__contains="failed",
    ).exists()


def test_provider_refund_success_settles_and_outages_stay_in_finance_queue(
    monkeypatch,
):
    payment = _payment(status=Payment.Status.SUCCEEDED)

    class SuccessfulProvider:
        def refund(self, *, payment, amount, reason=""):
            return RefundResult(
                ok=True,
                status="succeeded",
                provider_reference="PROV-OK",
                raw_response={"access_token": "secret"},
            )

    monkeypatch.setattr(refunds_module, "get_provider", lambda _: SuccessfulProvider())
    refund = create_refund(payment=payment, reason="Successful gateway refund")
    settled = request_provider_refund(refund)
    assert settled.status == Refund.Status.SUCCEEDED
    assert settled.raw_response["access_token"] == "***"
    payment.refresh_from_db()
    assert payment.status == Payment.Status.REFUNDED

    class BrokenProvider:
        def refund(self, *, payment, amount, reason=""):
            raise RuntimeError("gateway down")

    second_payment = _payment(status=Payment.Status.SUCCEEDED)
    monkeypatch.setattr(refunds_module, "get_provider", lambda _: BrokenProvider())
    second = create_refund(payment=second_payment, reason="Gateway outage")
    pending = request_provider_refund(second)
    assert pending.status == Refund.Status.PENDING
    assert second_payment.events.filter(
        event_type=PaymentEvent.EventType.REFUND,
        reason__contains="Provider refund error (RuntimeError)",
    ).exists()
    second_payment.refresh_from_db()
    assert second_payment.status == Payment.Status.SUCCEEDED


def test_financial_admin_never_exposes_an_editable_field():
    for model, admin_class in (
        (Payment, PaymentAdmin),
        (Refund, RefundAdmin),
        (PaymentEvent, PaymentEventAdmin),
        (PaymentWebhookEvent, PaymentWebhookEventAdmin),
    ):
        model_admin = admin_class(model, None)
        readonly = set(model_admin.get_readonly_fields(None, None))
        assert "id" in readonly
        assert model._meta.fields
        assert all(field.name in readonly for field in model._meta.fields)


def test_financial_models_have_safe_string_representations():
    payment = _payment(status=Payment.Status.SUCCEEDED)
    assert payment.reference in str(payment)
    assert payment.is_successful is True
    assert _payment(status=Payment.Status.EXPIRED).is_successful is False

    refund = create_refund(payment=payment, reason="Guest cancellation")
    assert refund.reference in str(refund)

    event = PaymentEvent.objects.create(
        payment=payment,
        event_type=PaymentEvent.EventType.MANUAL_CONFIRMATION,
    )
    assert payment.reference in str(event)
    assert PaymentEvent.objects.create(
        event_type=PaymentEvent.EventType.SECURITY_EVENT
    ).__str__().startswith("security_event · unlinked")

    webhook = PaymentWebhookEvent.objects.create(
        provider=Payment.Provider.MPESA, event_id="evt-1"
    )
    assert str(webhook) == "mpesa:evt-1"


def test_base_provider_contract_has_no_silent_success():
    provider = BaseProvider()

    with pytest.raises(NotImplementedError):
        provider.initiate(payment=None)
    assert provider.instructions() == {}
    with pytest.raises(NotImplementedError):
        provider.query_status(payment=None)
    with pytest.raises(NotImplementedError):
        provider.verify_signature(payload={}, headers={})

    result = provider.refund(payment=None, amount=Decimal("100"))
    assert result.ok is False
    assert result.status == "manual"


def test_provider_registry_rejects_unknown_and_disabled_methods(settings):
    assert is_enabled("cash") is False
    with pytest.raises(ProviderDisabled, match="Choose M-Pesa, card or bank transfer"):
        get_provider("cash")

    settings.PAYMENTS_CARD_ENABLED = False
    with pytest.raises(ProviderDisabled, match="not enabled"):
        get_provider(Payment.Provider.CARD)


def test_disabled_provider_is_translated_to_a_guest_safe_error():
    with pytest.raises(PaymentError, match="Choose M-Pesa, card or bank transfer"):
        _provider_or_error("cash")


def test_initiate_serializer_normalises_or_rejects_phone_numbers():
    missing = PaymentInitiateSerializer(data={"method": Payment.Provider.MPESA})
    assert not missing.is_valid()
    assert "phone" in missing.errors

    invalid = PaymentInitiateSerializer(
        data={"method": Payment.Provider.MPESA, "phone": "not-a-phone"}
    )
    assert not invalid.is_valid()
    assert "phone" in invalid.errors

    valid = PaymentInitiateSerializer(
        data={"method": Payment.Provider.CARD, "phone": "0712 345 678"}
    )
    assert valid.is_valid(), valid.errors
    assert valid.validated_data["phone"] == "254712345678"

    invalid_card = PaymentInitiateSerializer(
        data={"method": Payment.Provider.CARD, "phone": "not-a-phone"}
    )
    assert not invalid_card.is_valid()


def test_provider_result_payload_is_gateway_neutral():
    result = ProviderResult(
        ok=True,
        status="pending",
        provider_reference="CARD-1",
        checkout_request_id="CHECKOUT-1",
        message=" hosted checkout ",
        sandbox=True,
    )
    assert result_payload(result) == {
        "ok": True,
        "status": "pending",
        "provider_reference": "CARD-1",
        "checkout_request_id": "CHECKOUT-1",
        "message": " hosted checkout ",
        "sandbox": True,
    }


def test_public_id_migration_helpers_can_assign_and_reverse():
    class Row:
        def __init__(self):
            self.public_id = None
            self.saved_fields = None

        def save(self, *, update_fields):
            self.saved_fields = update_fields

    row = Row()

    class QuerySet:
        def __init__(self):
            self.update_kwargs = None

        def using(self, alias):
            assert alias == "default"
            return self

        def all(self):
            return self

        def iterator(self):
            return iter([row])

        def update(self, **kwargs):
            self.update_kwargs = kwargs
            return 1

    queryset = QuerySet()
    fake_apps = SimpleNamespace(
        get_model=lambda app_label, model_name: SimpleNamespace(objects=queryset)
    )
    schema_editor = SimpleNamespace(connection=SimpleNamespace(alias="default"))

    MIGRATION.assign_public_ids(fake_apps, schema_editor)
    assert isinstance(row.public_id, uuid.UUID)
    assert row.saved_fields == ["public_id"]

    MIGRATION.remove_public_ids(fake_apps, schema_editor)
    assert queryset.update_kwargs == {"public_id": None}
