from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from apps.bookings.services.pricing import calculate_quote
from apps.common.utils import hotel_today
from apps.rates.models import MealPlan, RatePlan
from apps.rooms.models import RoomType

pytestmark = pytest.mark.django_db


SUPPLEMENTS = {
    "breakfast": Decimal("1000.00"),
    "half-board": Decimal("2500.00"),
    "full-board": Decimal("4000.00"),
}


@pytest.fixture
def board_plans(db):
    plans = {}
    for code, supplement in SUPPLEMENTS.items():
        plans[code] = MealPlan.objects.create(
            code=code,
            name_en=code,
            name_sw=code,
            supplement_per_room_per_night=supplement,
            extra_person_per_night=Decimal("1500.00"),
            active=True,
        )
    return plans


def _room(slug: str, nightly_rate: str) -> RoomType:
    room = RoomType.objects.create(
        slug=slug,
        name_en=slug,
        name_sw=slug,
        sleeps=2,
        total_rooms=1,
        website_allotment=1,
        active=True,
    )
    RatePlan.objects.create(
        room_type=room,
        code="flexible",
        name="Flexible rate",
        weekday_rate=Decimal(nightly_rate),
        weekend_rate=Decimal(nightly_rate),
        min_nights=1,
        active=True,
    )
    return room


def _quote(room: RoomType, plan: MealPlan, guests: int):
    checkin = hotel_today() + timedelta(days=10)
    return calculate_quote(
        room_type=room,
        checkin=checkin,
        checkout=checkin + timedelta(days=1),
        guests=guests,
        meal_plan=plan,
        max_nights=30,
    )


@pytest.mark.parametrize(
    ("code", "one_guest", "two_guests"),
    [
        ("breakfast", 7000, 8500),
        ("half-board", 8500, 10000),
        ("full-board", 10000, 11500),
    ],
)
def test_confirmed_superior_and_deluxe_board_rates(board_plans, code, one_guest, two_guests):
    """Base 6,000 + board supplement, plus 1,500 for the second guest."""
    room = _room("superior", "6000.00")
    plan = board_plans[code]

    assert int(_quote(room, plan, 1).total) == one_guest
    assert int(_quote(room, plan, 2).total) == two_guests


@pytest.mark.parametrize(
    ("code", "one_guest", "two_guests"),
    [
        ("breakfast", 10000, 11500),
        ("half-board", 11500, 13000),
        ("full-board", 13000, 14500),
    ],
)
def test_confirmed_executive_suite_board_rates(board_plans, code, one_guest, two_guests):
    """The En-suite room is the hotel's Executive Suite (base 9,000)."""
    room = _room("en-suite", "9000.00")
    plan = board_plans[code]

    assert int(_quote(room, plan, 1).total) == one_guest
    assert int(_quote(room, plan, 2).total) == two_guests


def test_breakdown_is_board_plus_extra_guest_not_room_plus_meals(board_plans):
    room = _room("deluxe", "6000.00")
    plan = board_plans["breakfast"]

    quote = _quote(room, plan, 2)

    assert int(quote.board_total) == 7000
    assert int(quote.extra_guest_total) == 1500
    assert int(quote.total) == 8500
    assert [item["kind"] for item in quote.line_items] == ["board", "extra_guest"]
    assert quote.line_items[0]["label_en"] == "deluxe, breakfast"
    assert quote.line_items[0]["unit_amount"] == 7000
    assert quote.line_items[1]["unit_amount"] == 1500
    assert sum(item["amount"] for item in quote.line_items) == int(quote.total)


@pytest.mark.parametrize(
    ("slug", "base_rate", "code", "one_guest_total"),
    [
        ("superior", "6000.00", "breakfast", 7000),
        ("superior", "6000.00", "half-board", 8500),
        ("superior", "6000.00", "full-board", 10000),
        ("deluxe", "6000.00", "breakfast", 7000),
        ("deluxe", "6000.00", "half-board", 8500),
        ("deluxe", "6000.00", "full-board", 10000),
        ("twin", "6000.00", "breakfast", 7000),
        ("twin", "6000.00", "half-board", 8500),
        ("twin", "6000.00", "full-board", 10000),
        ("en-suite", "9000.00", "breakfast", 10000),
        ("en-suite", "9000.00", "half-board", 11500),
        ("en-suite", "9000.00", "full-board", 13000),
    ],
)
def test_every_confirmed_one_guest_board_total(board_plans, slug, base_rate, code, one_guest_total):
    """Lock the hotel's confirmed rate table, including all four room types."""

    assert int(_quote(_room(slug, base_rate), board_plans[code], 1).total) == one_guest_total


@pytest.mark.parametrize(
    ("code", "one_guest_total"),
    [
        ("breakfast", 7000),
        ("half-board", 8500),
        ("full-board", 10000),
    ],
)
def test_confirmed_extra_guest_is_1500_per_night(board_plans, code, one_guest_total):
    room = _room("superior", "6000.00")

    quote = _quote(room, board_plans[code], 2)

    assert int(quote.total) == one_guest_total + 1500


def test_tax_line_waits_for_hotel_confirmation(board_plans):
    """No 'Included' tax claim while tax_inclusion_confirmed is false."""

    room = _room("superior", "6000.00")
    plan = board_plans["breakfast"]
    checkin = hotel_today() + timedelta(days=10)

    def quote(**kwargs):
        return calculate_quote(
            room_type=room,
            checkin=checkin,
            checkout=checkin + timedelta(days=1),
            guests=1,
            meal_plan=plan,
            max_nights=30,
            **kwargs,
        )

    unconfirmed = quote(tax_included=True, tax_inclusion_confirmed=False)
    assert [item["kind"] for item in unconfirmed.line_items] == ["board"]
    assert not any(item.get("included") for item in unconfirmed.line_items)

    confirmed = quote(tax_included=True, tax_inclusion_confirmed=True)
    tax_lines = [item for item in confirmed.line_items if item["kind"] == "tax"]
    assert len(tax_lines) == 1
    assert tax_lines[0]["included"] is True
    assert tax_lines[0]["amount"] == 0
    assert tax_lines[0]["included_amount"] > 0

    added = quote(tax_included=False, tax_inclusion_confirmed=False)
    tax_lines = [item for item in added.line_items if item["kind"] == "tax"]
    assert len(tax_lines) == 1
    assert tax_lines[0]["included"] is False
    assert int(added.total) == 7000 + int(added.tax_total)
    assert sum(item["amount"] for item in added.line_items) == int(added.total)
