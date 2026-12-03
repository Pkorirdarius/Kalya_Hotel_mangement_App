"""Golden pricing table: server quote, booking, payment and confirmation agree.

Every case uses the hotel's confirmed board rates. The server is the single
source of truth: the quote endpoint, the created booking, the initiated payment
amount and the booking lookup (the confirmation/receipt source) must all return
the same total and the same line-item sum.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache

from apps.common.utils import hotel_today
from apps.rates.models import MealPlan, RatePlan, Season
from apps.rooms.models import Room, RoomType

pytestmark = pytest.mark.django_db


# Confirmed KES per night, one guest. En-suite carries Executive Suite rates.
# Twin uses Deluxe rates. Extra guest is 1,500/night on any board.
BOARD = {
    "breakfast": {"supplement": Decimal("1000.00"), "label_en": "Bed & breakfast"},
    "half-board": {"supplement": Decimal("2500.00"), "label_en": "Half board"},
    "full-board": {"supplement": Decimal("4000.00"), "label_en": "Full board"},
}
ROOMS = [
    # slug, name, room-only base, confirmed BB/HB/FB for one guest
    ("superior", "Superior Room", Decimal("6000.00"), 7000, 8500, 10000),
    ("deluxe", "Deluxe Room", Decimal("6000.00"), 7000, 8500, 10000),
    ("twin", "Twin Room", Decimal("6000.00"), 7000, 8500, 10000),
    ("en-suite", "En-suite Room", Decimal("9000.00"), 10000, 11500, 13000),
]
EXTRA_GUEST_PER_NIGHT = 1500


def _setup_catalog():
    plans = {}
    for code, meta in BOARD.items():
        plans[code] = MealPlan.objects.create(
            code=code,
            name_en=meta["label_en"],
            name_sw=code,
            supplement_per_room_per_night=meta["supplement"],
            extra_person_per_night=Decimal("1500.00"),
            active=True,
        )
    rooms = {}
    for slug, name, base, *_ in ROOMS:
        # Test-only capacity of 3 so the 3-guest extra-guest rate is exercised
        # in every golden case. Seed rooms still sleep 2 (see the capacity test).
        room = RoomType.objects.create(
            slug=slug,
            name_en=name,
            name_sw=name,
            sleeps=3,
            total_rooms=120,
            website_allotment=120,
            active=True,
        )
        RatePlan.objects.create(
            room_type=room,
            code="flexible",
            name="Flexible rate",
            weekday_rate=base,
            weekend_rate=base,
            min_nights=1,
            active=True,
        )
        # 27 golden cases per room type share the same dates; give each one a
        # physical slot so availability never masks a price assertion.
        for i in range(120):
            Room.objects.create(number=f"{slug.upper()}-{i + 1}", room_type=room)
        rooms[slug] = room
    return rooms, plans


def _expected_one_guest(slug: str, meal_code: str) -> int:
    room = next(r for r in ROOMS if r[0] == slug)
    idx = {"breakfast": 3, "half-board": 4, "full-board": 5}[meal_code]
    return room[idx]


def _expected_total(slug: str, meal_code: str, guests: int, nights: int) -> int:
    return (
        _expected_one_guest(slug, meal_code) * nights
        + EXTRA_GUEST_PER_NIGHT * max(0, guests - 1) * nights
    )


def _post_json(client, url, payload):
    return client.post(url, payload, format="json")


@pytest.fixture
def catalog(db):
    return _setup_catalog()


def test_golden_table_all_paths_agree(api, catalog):
    """Every room x board x guests(1-3) x nights(1-3) matches hand-calculated total."""
    checkin = hotel_today() + timedelta(days=20)

    rows = []
    mismatches = []
    for slug, name, *_ in ROOMS:
        for meal_code in BOARD:
            for guests in (1, 2, 3):
                for nights in (1, 2, 3):
                    # 108 API cases in one test would exhaust the public
                    # rate limits. Pricing is what is under test here;
                    # throttling has its own suite.
                    cache.clear()
                    checkout = checkin + timedelta(days=nights)
                    expected = _expected_total(slug, meal_code, guests, nights)
                    quote_payload = {
                        "room_type": slug,
                        "meal_plan": meal_code,
                        "checkin": checkin.isoformat(),
                        "checkout": checkout.isoformat(),
                        "guests": guests,
                    }

                    quote_res = _post_json(
                        api, "/api/v1/bookings/quote/", quote_payload
                    )
                    assert quote_res.status_code == 200, quote_res.content
                    q = quote_res.json()
                    quote_total = q["total"]
                    line_sum = sum(item["amount"] for item in q["line_items"])

                    booking_res = _post_json(
                        api,
                        "/api/v1/bookings/",
                        {
                            "quote": quote_payload,
                            "first_name": "Amina",
                            "last_name": "Otieno",
                            "email": "amina@example.com",
                            "phone": "0712345678",
                            "consent_privacy": True,
                            "language": "en",
                        },
                    )
                    assert booking_res.status_code == 201, booking_res.content
                    booking = booking_res.json()["booking"]
                    booking_total = booking["total"]
                    booking_line_sum = sum(
                        item["amount"] for item in booking["line_items"]
                    )

                    pay_res = _post_json(
                        api,
                        f"/api/v1/payments/bookings/{booking['reference']}/",
                        {
                            "method": "mpesa",
                            "phone": "0712345678",
                            "email": "amina@example.com",
                        },
                    )
                    assert pay_res.status_code == 201, pay_res.content
                    payment_amount = pay_res.json()["payment"]["amount"]

                    # Confirmation/receipt source: the booking lookup response.
                    lookup_res = api.get(
                        f"/api/v1/bookings/{booking['reference']}/",
                        {"email": "amina@example.com"},
                    )
                    assert lookup_res.status_code == 200, lookup_res.content
                    confirm = lookup_res.json()
                    confirm_total = confirm["total"]
                    confirm_line_sum = sum(
                        item["amount"] for item in confirm["line_items"]
                    )

                    ok = (
                        quote_total
                        == booking_total
                        == payment_amount
                        == confirm_total
                        == expected
                        and line_sum
                        == booking_line_sum
                        == confirm_line_sum
                        == expected
                    )
                    rows.append(
                        (
                            name,
                            meal_code,
                            guests,
                            nights,
                            expected,
                            quote_total,
                            booking_total,
                            payment_amount,
                            confirm_total,
                            ok,
                        )
                    )
                    if not ok:
                        mismatches.append(
                            f"{slug}/{meal_code}/g{guests}/n{nights}: expected {expected}, "
                            f"quote={quote_total} booking={booking_total} "
                            f"payment={payment_amount} confirm={confirm_total} "
                            f"line_sums={line_sum}/{booking_line_sum}/{confirm_line_sum}"
                        )

    header = (
        "room | board | g | n | expected | quote | booking | payment | confirm | ok"
    )
    print("\nGOLDEN PRICING TABLE")
    print(header)
    print("-" * len(header))
    for r in rows:
        print(
            f"{r[0]:12} | {r[1]:10} | {r[2]} | {r[3]} | {r[4]:>8} | "
            f"{r[5]!s:>8} | {r[6]!s:>8} | {r[7]!s:>8} | {r[8]!s:>8} | {r[9]}"
        )

    assert len(rows) == 108
    assert not mismatches, "Golden pricing mismatches:\n" + "\n".join(mismatches)


def test_golden_season_rate_case(api, catalog):
    """Season override changes the board total; all paths still agree."""
    rooms, _ = catalog
    room = rooms["superior"]
    plan = room.rate_plans.get(code="flexible")
    checkin = hotel_today() + timedelta(days=40)
    checkout = checkin + timedelta(days=2)
    Season.objects.create(
        rate_plan=plan,
        name="Peak",
        start_date=checkin,
        end_date=checkout - timedelta(days=1),
        weekday_rate=Decimal("8000.00"),
        weekend_rate=Decimal("8000.00"),
        priority=10,
        active=True,
    )
    # Base becomes 8,000 for those nights: BB one guest = (8000+1000)*2 = 18,000
    # two guests add 1,500*1*2 = 3,000 => 21,000.
    expected = 21000
    quote_payload = {
        "room_type": "superior",
        "meal_plan": "breakfast",
        "checkin": checkin.isoformat(),
        "checkout": checkout.isoformat(),
        "guests": 2,
    }
    q = _post_json(api, "/api/v1/bookings/quote/", quote_payload)
    assert q.status_code == 200, q.content
    qd = q.json()
    b = _post_json(
        api,
        "/api/v1/bookings/",
        {
            "quote": quote_payload,
            "first_name": "Amina",
            "last_name": "Otieno",
            "email": "amina@example.com",
            "phone": "0712345678",
            "consent_privacy": True,
            "language": "en",
        },
    )
    assert b.status_code == 201, b.content
    booking = b.json()["booking"]
    p = _post_json(
        api,
        f"/api/v1/payments/bookings/{booking['reference']}/",
        {"method": "mpesa", "phone": "0712345678", "email": "amina@example.com"},
    )
    assert p.status_code == 201, p.content
    lookup = api.get(
        f"/api/v1/bookings/{booking['reference']}/",
        {"email": "amina@example.com"},
    ).json()

    assert (
        qd["total"]
        == booking["total"]
        == p.json()["payment"]["amount"]
        == lookup["total"]
        == expected
    )
    assert sum(i["amount"] for i in qd["line_items"]) == expected
    assert sum(i["amount"] for i in booking["line_items"]) == expected
    assert sum(i["amount"] for i in lookup["line_items"]) == expected
    board = [i for i in qd["line_items"] if i["kind"] == "board"]
    assert len(board) == 1
    assert board[0]["unit_amount"] == 9000
    assert board[0]["amount"] == 18000


def test_seed_room_capacity_rejects_a_third_guest(api, room_type, meal_plan, stay_dates):
    """Seed rooms sleep 2; a third guest is rejected rather than silently priced."""
    checkin, checkout = stay_dates
    response = _post_json(
        api,
        "/api/v1/bookings/quote/",
        {
            "room_type": room_type.slug,
            "meal_plan": meal_plan.code,
            "checkin": checkin.isoformat(),
            "checkout": checkout.isoformat(),
            "guests": 3,
        },
    )
    assert response.status_code == 400, response.content
