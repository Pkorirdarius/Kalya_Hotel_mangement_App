"""Hosted card verification shared by IPN, return/cancel and the fallback job.

The gateway's IPN body is never trusted for the final status. Every path calls
the provider's transaction-status endpoint and compares the authoritative order
reference, amount and KES currency with the stored ``Payment`` before the
existing ``complete_payment()`` / ``transition()`` services may settle it.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone

from .models import Payment, PaymentWebhookEvent
from .providers.base import ProviderResult
from .providers.registry import ProviderDisabled, get_provider, is_enabled
from .refunds import RefundError, create_refund
from .sanitize import redact_payload
from .services import InvalidCallback, _mark_for_review, complete_payment
from .transitions import IllegalTransition, record_payment_event, record_security_event

logger = logging.getLogger(__name__)

IPN_PROVIDER = "card_ipn"
SETTLED = (
    Payment.Status.SUCCEEDED,
    Payment.Status.PARTIALLY_REFUNDED,
    Payment.Status.REFUNDED,
)


def _field(body: dict, *names: str, default=""):
    for name in names:
        if name in body and body[name] not in (None, ""):
            return body[name]
    return default


def _uuid_or_none(value: str):
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _event(provider: str, event_id: str, payload: dict, signature_valid: bool):
    """Persist the callback before applying it; duplicates become no-ops."""

    try:
        event, created = PaymentWebhookEvent.objects.get_or_create(
            provider=provider,
            event_id=event_id[:160],
            defaults={
                "signature_valid": signature_valid,
                "payload": redact_payload(payload),
            },
        )
    except IntegrityError:
        event = PaymentWebhookEvent.objects.get(
            provider=provider, event_id=event_id[:160]
        )
        created = False
    return event, created


def _flag_and_refund(
    payment: Payment, *, amount, reason: str, transaction_id: str, kind: str
) -> None:
    """Money may have arrived, but it cannot safely be applied; queue a refund."""

    _mark_for_review(
        payment,
        reason,
        kind=kind,
        metadata={"transaction_id": transaction_id},
    )
    try:
        create_refund(
            payment=payment,
            amount=amount or None,
            reason=reason[:255],
            idempotency_key=f"card-{kind}-{transaction_id}"[:80],
            allow_unsettled=True,
            allow_excess=True,
        )
    except RefundError:
        logger.info("Card refund already queued for %s", transaction_id)


def _provider_outage(payment: Payment, result, source: str) -> dict:
    """Timeouts and 5xx leave the payment pending and flagged, never failed."""

    failure = getattr(result, "failure_code", "") or "error"
    reason = (
        f"Card status query unavailable ({failure}); "
        "keep pending for staff verification."
    )
    _mark_for_review(payment, reason, kind="card_status_unavailable")
    record_payment_event(
        event_type="webhook",
        payment=payment,
        to_status=payment.status,
        reason=f"{source}: {reason}",
        metadata={
            "source": source,
            "failure_code": result.failure_code,
        },
    )
    return {"outcome": "errors", "reason": reason}


def verify_card_payment(
    payment: Payment, *, source: str, claimed_status: str = ""
) -> dict:
    """Re-query the gateway and settle only an exact, authoritative match."""

    summary = {"outcome": "pending", "reason": ""}
    if payment.provider != Payment.Provider.CARD:
        return {**summary, "outcome": "errors", "reason": "Not a card payment."}
    try:
        provider = get_provider(Payment.Provider.CARD)
    except ProviderDisabled:
        return {**summary, "reason": "Card payments are not enabled."}

    try:
        result = provider.query_status(payment=payment)
    except Exception as exc:  # provider outage is not a payment failure
        logger.warning("Card status query failed (%s)", type(exc).__name__)
        return _provider_outage(
            payment,
            ProviderResult(
                ok=False,
                status="error",
                failure_code=type(exc).__name__,
            ),
            source,
        )

    if result.status == "error":
        return _provider_outage(payment, result, source)
    if result.status == "pending":
        record_payment_event(
            event_type="webhook",
            payment=payment,
            reason=f"{source}: card gateway has no confirmation yet",
            metadata={"source": source, "claimed_status": claimed_status[:32]},
        )
        return summary

    if result.status == "failed":
        try:
            payment = complete_payment(
                payment=payment,
                success=False,
                provider_reference=result.provider_reference,
                failure_code=result.failure_code or "gateway_failed",
                failure_message=result.failure_message or "The card payment failed.",
                raw_response=result.raw_response,
            )
        except IllegalTransition:
            # A duplicate tracking id must not overwrite another payment's
            # identity. Mark the failure without persisting that reference.
            payment = complete_payment(
                payment=payment,
                success=False,
                failure_code=result.failure_code or "gateway_failed",
                failure_message=result.failure_message or "The card payment failed.",
                raw_response=result.raw_response,
            )
        record_payment_event(
            event_type="webhook",
            payment=payment,
            to_status=Payment.Status.FAILED,
            reason=f"{source}: card gateway reported a failed payment",
            metadata={"source": source},
        )
        return {**summary, "outcome": "failed"}

    if result.status != "succeeded":
        # Never infer success from an unrecognised provider status.
        return _provider_outage(payment, result, source)

    # The gateway says the money arrived. Re-check under the payment lock via
    # complete_payment()/transition(); a concurrent IPN and return can both
    # verify here but only one transition can succeed.
    current = Payment.objects.get(pk=payment.pk)
    if current.status in SETTLED:
        return {**summary, "outcome": "succeeded"}
    if current.status not in (Payment.Status.INITIATED, Payment.Status.PENDING):
        reason = "Card payment arrived after the booking/pass was no longer payable."
        _flag_and_refund(
            current,
            amount=result.amount or None,
            reason=reason,
            transaction_id=result.provider_reference or current.reference,
            kind="late_card_payment",
        )
        return {**summary, "outcome": "errors", "reason": reason}

    tracking_id = str(result.provider_reference or "").strip()
    reason = ""
    if not tracking_id:
        reason = "Card status response did not include an order tracking id."
    if not reason and result.merchant_request_id:
        expected = {str(current.public_id), current.reference}
        if str(result.merchant_request_id) not in expected:
            reason = "Card status order reference does not match this payment."
    if not reason:
        try:
            amount = Decimal(str(result.amount))
        except (InvalidOperation, TypeError, ValueError):
            reason = "Card status response did not include a valid amount."
        else:
            if amount <= 0 or amount != current.amount:
                reason = (
                    f"Card status amount {amount} does not match the expected "
                    f"{current.amount}."
                )
    if not reason and (result.currency or "").upper() != "KES":
        reason = "Card status currency is not KES."
    if not reason and current.currency != "KES":
        reason = "The payment currency is not KES."
    if not reason and tracking_id:
        duplicate = (
            Payment.objects.filter(
                provider=Payment.Provider.CARD, provider_reference=tracking_id
            )
            .exclude(pk=current.pk)
            .exists()
        )
        if duplicate:
            error = f"Card transaction {tracking_id} already belongs to another payment."
            _mark_for_review(
                current,
                error,
                kind="duplicate_provider_reference",
                metadata={"transaction_id": tracking_id},
            )
            return {**summary, "outcome": "errors", "reason": error}

    if reason:
        _flag_and_refund(
            current,
            amount=result.amount or None,
            reason=reason,
            transaction_id=tracking_id or current.reference,
            kind="card_status_mismatch",
        )
        return {**summary, "outcome": "errors", "reason": reason}

    try:
        complete_payment(
            payment=current,
            success=True,
            provider_reference=tracking_id,
            raw_response=result.raw_response,
        )
    except IllegalTransition:
        current.refresh_from_db()
        if current.status not in SETTLED:
            error = "Card payment could not be confirmed by the state machine."
            _mark_for_review(current, error, kind="card_transition_conflict")
            return {**summary, "outcome": "errors", "reason": error}
    record_payment_event(
        event_type="webhook",
        payment=current,
        to_status=Payment.Status.SUCCEEDED,
        reason=f"{source}: card gateway confirmed {tracking_id}",
        metadata={
            "source": source,
            "transaction_id": tracking_id,
            "claimed_status": claimed_status[:32],
        },
    )
    return {**summary, "outcome": "succeeded"}


@transaction.atomic
def process_card_ipn(payload, *, signature_valid: bool = True) -> dict:
    """Idempotent IPN handler. Always answers generically; never trusts the body."""

    if not isinstance(payload, dict):
        raise InvalidCallback("IPN body must be a JSON object.")
    tracking_id = str(
        _field(payload, "OrderTrackingId", "order_tracking_id", "transaction_id")
    )
    merchant_reference = str(
        _field(
            payload,
            "OrderMerchantReference",
            "merchant_reference",
            "reference",
        )
    )
    claimed_status = str(
        _field(payload, "OrderNotificationType", "status", "event", default="")
    )
    event_id = str(
        _field(payload, "NotificationId", "event_id", "id")
        or f"{merchant_reference}:{tracking_id}:{claimed_status}"
    )
    if not event_id or event_id == ":":
        raise InvalidCallback("IPN body has no event identifier.")

    event, created = _event(IPN_PROVIDER, event_id, payload, signature_valid)
    if not created and event.processed:
        return {"status": "accepted"}

    if not signature_valid:
        record_security_event(
            kind="invalid_card_ipn_signature",
            detail="The card IPN signature did not verify.",
            metadata={"event_id": event_id},
        )
        event.error = "The card IPN signature did not verify."
    elif not settings.PAYMENTS_CARD_ENABLED:
        event.error = "Card payments are not enabled."
        record_security_event(
            kind="card_ipn_disabled",
            detail=event.error,
            metadata={"event_id": event_id},
        )
    elif not tracking_id and not merchant_reference:
        event.error = "The IPN did not identify an order."
        record_security_event(
            kind="invalid_card_ipn_payload",
            detail=event.error,
            metadata={"event_id": event_id},
        )
    else:
        payment = None
        if merchant_reference:
            payment = Payment.objects.filter(
                provider=Payment.Provider.CARD, reference__iexact=merchant_reference
            ).first()
            if payment is None:
                public_id = _uuid_or_none(merchant_reference)
                if public_id is not None:
                    payment = Payment.objects.filter(
                        provider=Payment.Provider.CARD, public_id=public_id
                    ).first()
        if payment is None and tracking_id:
            payment = Payment.objects.filter(
                provider=Payment.Provider.CARD, provider_reference=tracking_id
            ).first()
            if payment is None:
                payment = Payment.objects.filter(
                    provider=Payment.Provider.CARD, checkout_request_id=tracking_id
                ).first()
        if payment is None:
            event.error = "The IPN order reference does not match a payment."
            record_security_event(
                kind="unknown_card_ipn_order",
                detail=event.error,
                metadata={"event_id": event_id, "tracking_id": tracking_id[:40]},
            )
        else:
            outcome = verify_card_payment(
                payment, source="ipn", claimed_status=claimed_status
            )
            event.error = outcome["reason"]

    event.processed = True
    event.save(update_fields=("processed", "error"))
    return {"status": "accepted"}


def query_stale_card_payments(*, limit: int = 50, now=None) -> dict:
    """Fallback verification for hosted checkouts whose IPN never arrived."""

    counts = {
        "queried": 0,
        "succeeded": 0,
        "failed": 0,
        "pending": 0,
        "errors": 0,
    }
    if not is_enabled(Payment.Provider.CARD):
        return counts

    now = now or timezone.now()
    stale_minutes = max(1, settings.CARD_QUERY_STALE_MINUTES)
    cutoff = now - timedelta(minutes=stale_minutes)
    queryset = Payment.objects.filter(
        provider=Payment.Provider.CARD,
        status__in=(Payment.Status.INITIATED, Payment.Status.PENDING),
    ).filter(
        Q(last_queried_at__isnull=True, updated_at__lte=cutoff)
        | Q(last_queried_at__lte=cutoff)
    )
    max_attempts = settings.CARD_QUERY_MAX_ATTEMPTS
    if max_attempts > 0:
        queryset = queryset.filter(query_attempts__lt=max_attempts)

    for payment in queryset.order_by("updated_at")[:limit]:
        # Reserve the attempt before the network call so an outage cannot make
        # every job run query the same checkout request.
        Payment.objects.filter(pk=payment.pk).update(
            query_attempts=F("query_attempts") + 1,
            last_queried_at=now,
        )
        counts["queried"] += 1
        outcome = verify_card_payment(payment, source="fallback")
        counts[outcome["outcome"]] += 1
        # Only a still-open payment that has exhausted its checks goes to the
        # queue. A confirmed payment must not be flagged just because it was the
        # last allowed attempt.
        if (
            outcome["outcome"] in ("pending", "errors")
            and 0 < max_attempts <= int(payment.query_attempts) + 1
        ):
            current = Payment.objects.get(pk=payment.pk)
            if (
                current.status in (Payment.Status.INITIATED, Payment.Status.PENDING)
                and not current.requires_review
            ):
                _mark_for_review(
                    current,
                    "Card gateway could not confirm this payment after the allowed "
                    "number of checks; staff must reconcile it.",
                    kind="card_query_limit",
                )
    return counts
