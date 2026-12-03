"""Hotel-confirmed contact and cancellation policy stay consistent.

The phone number and cancellation terms are hotel-supplied facts. The terms are
generated once in ``apps.common.policies`` and seeded into the CMS; the frontend
renders the generated quote/booking notice instead of keeping its own copy.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from apps.bookings.models import Booking
from apps.common.models import HotelSetting
from apps.common.policies import cancellation_notice, cancellation_policy_body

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

    def test_policy_notice_and_full_body_use_the_same_refund_rules(self):
        for hours in (24, 48):
            en_notice = cancellation_notice(hours, "en")
            en_body = cancellation_policy_body(hours, "en")
            sw_notice = cancellation_notice(hours, "sw")
            sw_body = cancellation_policy_body(hours, "sw")
            for text in (en_notice, en_body, sw_notice, sw_body):
                self.assertIn(str(hours), text)
                self.assertIn("50%", text)
            self.assertIn("Free cancellation until", en_notice)
            self.assertIn("Within", en_notice)
            self.assertIn("No-show: no refund.", en_notice)
            self.assertIn("No-show: if you do not arrive, there is no refund.", en_body)
            self.assertIn("Usipofika", sw_notice)
            self.assertIn("Usipofika", sw_body)

        self.assertIn("24 hours", cancellation_notice(24, "en"))
        self.assertNotIn("24 hours", cancellation_notice(48, "en"))

    def test_seed_policy_is_generated_from_the_policy_helper(self):
        seed = (ROOT / "backend/apps/common/management/commands/seed_hotel.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("cancellation_policy_body(24, \"en\")", seed)
        self.assertIn("cancellation_policy_body(24, \"sw\")", seed)
        self.assertIn("tax_inclusion_confirmed = False", seed)

    def test_frontend_has_no_hardcoded_refund_terms(self):
        translations = (ROOT / "frontend/src/i18n.ts").read_text(encoding="utf-8")
        self.assertNotIn("50%", translations)
        self.assertNotIn("No-show: no refund", translations)
