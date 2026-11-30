"""Provider selection and feature flags.

Booking/gym code asks this module for a provider. Providers themselves never
touch booking state, and no caller outside `payments` imports a provider class.
"""

from __future__ import annotations

from django.conf import settings

from apps.payments.models import Payment

from .base import BaseProvider
from .card import BankTransferProvider, StubCardProvider
from .mpesa import MpesaDarajaProvider
from .pesapal import PesapalProvider

PROVIDERS: dict[str, type[BaseProvider]] = {
    Payment.Provider.MPESA: MpesaDarajaProvider,
    Payment.Provider.CARD: StubCardProvider,
    Payment.Provider.BANK_TRANSFER: BankTransferProvider,
}

FEATURE_FLAGS = {
    Payment.Provider.MPESA: "PAYMENTS_MPESA_ENABLED",
    Payment.Provider.CARD: "PAYMENTS_CARD_ENABLED",
    Payment.Provider.BANK_TRANSFER: "PAYMENTS_BANK_ENABLED",
}


class ProviderDisabled(ValueError):
    pass


def is_enabled(method: str) -> bool:
    flag = FEATURE_FLAGS.get(method)
    if flag is None:
        return False
    return bool(getattr(settings, flag, False))


def get_configured_provider(method: str) -> BaseProvider:
    """Return the adapter selected by environment, ignoring feature flags.

    Callbacks need the adapter's signature rules even when guest checkout is
    temporarily disabled; settlement still goes through guarded services.
    """

    adapter = PROVIDERS.get(method)
    if method == Payment.Provider.CARD:
        # The stub stays the local/CI default. Production refuses to start when
        # card payments are enabled with it, so this cannot silently go live.
        if settings.CARD_GATEWAY.strip().lower() == "pesapal":
            adapter = PesapalProvider
    if adapter is None:
        raise ProviderDisabled("Choose M-Pesa, card or bank transfer.")
    return adapter()


def get_provider(method: str) -> BaseProvider:
    """Return the configured adapter for an enabled payment method."""

    provider = get_configured_provider(method)
    if not is_enabled(method):
        raise ProviderDisabled("That payment method is not enabled.")
    return provider
