"""Single entry point for every payment state change.

All callers (providers, callbacks, staff actions, refunds and jobs) go through
`transition()`. It locks the payment row, rejects illegal transitions, treats a
duplicate callback as a no-op, and writes an append-only `PaymentEvent`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from django.db import transaction

from apps.common.audit import record_audit
from apps.common.context import get_current_user, get_request_id

from .models import Payment, PaymentEvent
from .sanitize import redact_payload, scrub_text

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TransitionResult:
    payment: Payment
    changed: bool
    from_status: str
    to_status: str


class IllegalTransition(ValueError):
    """Raised when a caller tries to bypass the payment state machine."""


ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    Payment.Status.INITIATED: frozenset(
        {
            Payment.Status.PENDING,
            Payment.Status.SUCCEEDED,  # a callback may race the initiate write
            Payment.Status.FAILED,
            Payment.Status.CANCELLED,
            Payment.Status.EXPIRED,
        }
    ),
    Payment.Status.PENDING: frozenset(
        {
            Payment.Status.SUCCEEDED,
            Payment.Status.FAILED,
            Payment.Status.CANCELLED,
            Payment.Status.EXPIRED,
        }
    ),
    Payment.Status.FAILED: frozenset(
        {
            Payment.Status.PENDING,  # a guest retry
            Payment.Status.CANCELLED,
        }
    ),
    Payment.Status.SUCCEEDED: frozenset(
        {
            Payment.Status.REFUNDED,
            Payment.Status.PARTIALLY_REFUNDED,
        }
    ),
    Payment.Status.PARTIALLY_REFUNDED: frozenset({Payment.Status.REFUNDED}),
    Payment.Status.CANCELLED: frozenset(),
    Payment.Status.EXPIRED: frozenset(),
    Payment.Status.REFUNDED: frozenset(),
}

# Only these non-status fields may be changed by a transition. Money-defining
# fields (amount, currency, provider, booking) are deliberately absent: amounts
# are computed by the booking service and must never be overwritten by a callback.
UPDATABLE_FIELDS = frozenset(
    {
        "provider_reference",
        "checkout_request_id",
        "merchant_request_id",
        "failure_code",
        "failure_message",
        "raw_request",
        "raw_response",
        "redirect_url",
        "requires_review",
        "review_reason",
        "paid_at",
        "refunded_at",
        "phone",
    }
)


def record_payment_event(
    *,
    event_type: str,
    payment: Payment | None = None,
    from_status: str = "",
    to_status: str = "",
    reason: str = "",
    actor=None,
    metadata: dict | None = None,
    request_id: str | None = None,
) -> PaymentEvent:
    """Append one immutable event. Corrections are new events, never edits."""

    actor = actor or get_current_user()
    if actor is not None and not getattr(actor, "is_authenticated", False):
        actor = None
    return PaymentEvent.objects.create(
        payment=payment,
        event_type=event_type,
        from_status=from_status,
        to_status=to_status,
        reason=scrub_text(reason)[:255],
        actor=actor,
        metadata=redact_payload(metadata or {}),
        request_id=(request_id or get_request_id() or "")[:64],
    )


def record_security_event(
    *,
    kind: str,
    detail: str,
    payment: Payment | None = None,
    metadata: dict | None = None,
) -> PaymentEvent:
    """Security-relevant callback abuse, signature failures and mismatches."""

    logger.warning(
        "payment.security_event kind=%s detail=%s", kind, scrub_text(detail)[:120]
    )
    return record_payment_event(
        event_type=PaymentEvent.EventType.SECURITY_EVENT,
        payment=payment,
        reason=f"{kind}: {detail}",
        metadata={"kind": kind, **(metadata or {})},
    )


@transaction.atomic
def transition(
    payment: Payment,
    new_status: str,
    *,
    reason: str = "",
    actor=None,
    metadata: dict | None = None,
    set_fields: dict | None = None,
    force: bool = False,
) -> TransitionResult:
    """Move a payment to `new_status` exactly once, under a row lock.

    `force=True` is reserved for audited staff corrections (front-desk undo);
    normal provider and callback paths must respect `ALLOWED_TRANSITIONS`.
    """

    if new_status not in Payment.Status.values:
        raise IllegalTransition(f"Unknown payment status: {new_status}")
    fields = dict(set_fields or {})
    unknown = set(fields) - UPDATABLE_FIELDS
    if unknown:
        raise IllegalTransition(
            f"Fields cannot be changed by a payment transition: {', '.join(sorted(unknown))}"
        )

    locked = Payment.objects.select_for_update().get(pk=payment.pk)
    from_status = locked.status
    if from_status == new_status:
        # Duplicate callback or repeated staff click: no status change, no event.
        return TransitionResult(locked, False, from_status, new_status)

    if not force and new_status not in ALLOWED_TRANSITIONS.get(from_status, frozenset()):
        raise IllegalTransition(
            f"Cannot move payment {locked.reference} from {from_status} to {new_status}."
        )

    provider_reference = str(fields.get("provider_reference", locked.provider_reference) or "")
    if provider_reference:
        clash = (
            Payment.objects.filter(provider=locked.provider, provider_reference=provider_reference)
            .exclude(pk=locked.pk)
            .exists()
        )
        if clash:
            raise IllegalTransition(
                "Another payment already uses that provider reference."
            )

    for key, value in fields.items():
        setattr(locked, key, value)
    locked.status = new_status
    locked.save(update_fields=(*fields.keys(), "status", "updated_at"))

    event = record_payment_event(
        event_type=PaymentEvent.EventType.STATUS_TRANSITION,
        payment=locked,
        from_status=from_status,
        to_status=new_status,
        reason=reason,
        actor=actor,
        metadata=metadata,
    )
    record_audit(
        f"payment.{new_status}",
        actor=actor,
        entity_type="payment",
        entity_id=locked.reference,
        metadata={
            "from_status": from_status,
            "event_id": event.pk,
            "provider": locked.provider,
        },
    )
    return TransitionResult(locked, True, from_status, new_status)


@transaction.atomic
def override_payment_amount(
    payment: Payment,
    new_amount,
    *,
    reason: str,
    actor=None,
) -> Payment:
    """The only supported way to change a payment amount.

    Prices normally come from the booking quote. A staff correction is allowed
    only before settlement and always writes a PaymentEvent plus an AuditLog
    entry, so finance can explain the difference against the provider statement.
    """

    try:
        amount = Decimal(str(new_amount))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise IllegalTransition("Enter a valid KES amount.") from exc
    if amount <= 0:
        raise IllegalTransition("A payment amount must be greater than zero.")
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise IllegalTransition("Give a clear reason for the price override.")

    locked = Payment.objects.select_for_update().get(pk=payment.pk)
    if locked.status not in (Payment.Status.INITIATED, Payment.Status.PENDING):
        raise IllegalTransition(
            "A settled payment cannot be repriced; issue a refund instead."
        )
    old_amount = locked.amount
    if old_amount == amount:
        return locked

    locked.amount = amount
    locked.save(update_fields=("amount", "updated_at"))
    event = record_payment_event(
        event_type=PaymentEvent.EventType.PRICE_OVERRIDE,
        payment=locked,
        from_status=str(old_amount),
        to_status=str(amount),
        reason=reason,
        actor=actor,
        metadata={
            "old_amount": str(old_amount),
            "new_amount": str(amount),
            "currency": locked.currency,
        },
    )
    record_audit(
        "payment.price_override",
        actor=actor,
        entity_type="payment",
        entity_id=locked.reference,
        metadata={
            "old_amount": str(old_amount),
            "new_amount": str(amount),
            "event_id": event.pk,
        },
    )
    return locked
