"""Postgres-only race tests for the single locked payment transition service.

SQLite serialises writes and cannot demonstrate row-lock behaviour, so CI runs
this file against Postgres 16. A skip is treated as a CI failure.
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from django.db import connections

from apps.payments.models import Payment, PaymentEvent
from apps.payments.transitions import IllegalTransition, transition

pytestmark = pytest.mark.django_db(transaction=True)


def _using_postgres() -> bool:
    return connections["default"].vendor == "postgresql"


def _payment() -> Payment:
    return Payment.objects.create(
        reference=f"PAY-{uuid.uuid4().hex[:8].upper()}",
        purpose=Payment.Purpose.ROOM_BOOKING,
        amount=Decimal("1000.00"),
        currency="KES",
        provider=Payment.Provider.CARD,
        status=Payment.Status.PENDING,
    )


@pytest.mark.skipif(
    not _using_postgres(), reason="Row-lock transition race needs Postgres"
)
def test_only_one_concurrent_transition_wins():
    payment = _payment()

    def attempt(target: str):
        try:
            with connections["default"].cursor():
                result = transition(payment, target, reason="Concurrent callback")
            return "changed" if result.changed else "noop"
        except IllegalTransition:
            return "illegal"
        finally:
            connections.close_all()

    # FAILED -> CANCELLED is a legal staff correction, so use two mutually
    # exclusive provider outcomes to prove only one callback can settle.
    targets = [Payment.Status.SUCCEEDED, Payment.Status.FAILED]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, targets))

    assert results.count("changed") == 1
    payment.refresh_from_db()
    assert payment.status in targets
    assert PaymentEvent.objects.filter(
        payment=payment, event_type=PaymentEvent.EventType.STATUS_TRANSITION
    ).count() == 1


@pytest.mark.skipif(
    not _using_postgres(), reason="Row-lock duplicate no-op needs Postgres"
)
def test_duplicate_callbacks_confirm_only_once():
    payment = _payment()

    def attempt():
        try:
            result = transition(payment, Payment.Status.SUCCEEDED, reason="Duplicate")
            return result.changed
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: attempt(), range(6)))

    assert results.count(True) == 1
    assert PaymentEvent.objects.filter(
        payment=payment, event_type=PaymentEvent.EventType.STATUS_TRANSITION
    ).count() == 1
