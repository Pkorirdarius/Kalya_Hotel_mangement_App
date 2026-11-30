"""Hotel-confirmed contact and cancellation policy stay consistent.

The phone number and cancellation terms are hotel-supplied facts. They are
seeded into the CMS and mirrored in the frontend config/i18n, so a drift between
those sources would show guests the wrong number or the wrong refund rule.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from apps.bookings.models import Booking
from apps.common.models import HotelSetting

ROOT = Path(__file__).resolve().parents[4]


class HotelContactAndCancellationTests(SimpleTestCase):
    def test_backend_phone_and_cutoff_use_the_confirmed_values(self):
        self.assertEqual(settings.HOTEL["PHONE"], "0724724298")
        self.assertEqual(settings.HOTEL["PHONE_HREF"], "tel:+254724724298")
        self.assertEqual(settings.HOTEL["CANCELLATION_CUTOFF_HOURS"], 24)
        self.assertEqual(HotelSetting._meta.get_field("cancellation_cutoff_hours").default, 24)
        self.assertEqual(Booking._meta.get_field("cancellation_cutoff_hours").default, 24)

    def test_frontend_config_matches_the_backend_contact(self):
        hotelts = (ROOT / "frontend/src/config/hotel.ts").read_text(encoding="utf-8")
        self.assertIn("phoneDisplay: '0724724298'", hotelts)
        self.assertIn("phoneHref: 'tel:+254724724298'", hotelts)
        self.assertIn("whatsappNumber: '254724724298'", hotelts)

    def test_seeded_policy_and_frontend_copy_include_the_refund_rules(self):
        seed = (ROOT / "backend/apps/common/management/commands/seed_hotel.py").read_text(
            encoding="utf-8"
        )
        translations = (ROOT / "frontend/src/i18n.ts").read_text(encoding="utf-8")
        for source in (seed, translations):
            self.assertIn("24 hours", source)
            self.assertIn("50%", source)
            self.assertIn("No-show", source)
