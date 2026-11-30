"""Payment provider contract.

Every provider returns provider-neutral data; the domain service is responsible
for persisting Payment rows and moving booking/gym state. Providers never store
card data and never log full request/response payloads containing personal data.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class RefundResult:
    """Provider-neutral refund response.

    `status="manual"` means the provider did not confirm a refund; the Refund
    stays pending for finance and the payment is not marked as returned.
    """

    ok: bool = False
    status: str = "manual"
    provider_reference: str = ""
    failure_code: str = ""
    failure_message: str = ""
    message: str = ""
    raw_request: dict = field(default_factory=dict)
    raw_response: dict = field(default_factory=dict)


@dataclass
class ProviderResult:
    ok: bool
    status: str = "pending"
    provider_reference: str = ""
    checkout_request_id: str = ""
    merchant_request_id: str = ""
    redirect_url: str = ""
    failure_code: str = ""
    failure_message: str = ""
    message: str = ""
    # Authoritative amount/payer returned by a query or callback. The domain
    # service still checks these against the stored Payment before settling it.
    amount: str = ""
    currency: str = ""
    phone: str = ""
    raw_request: dict = field(default_factory=dict)
    raw_response: dict = field(default_factory=dict)
    sandbox: bool = False


class PaymentProviderError(RuntimeError):
    pass


class BaseProvider:
    code = ""
    label = ""

    def initiate(self, *, payment, phone: str = "") -> ProviderResult:
        raise NotImplementedError

    def instructions(self) -> dict:
        return {}

    def query_status(self, *, payment) -> ProviderResult:
        """Ask the provider for the authoritative status (STK Query, IPN query)."""

        raise NotImplementedError

    def verify_signature(
        self, *, payload: dict, headers: dict, secret: str = "", body: bytes = b""
    ) -> bool:
        """Return True only when a webhook signature/IPN hash is valid.

        `body` is the exact bytes received, because gateways sign the raw JSON
        rather than a re-serialised Python dict. Providers may fall back to a
        canonical JSON form when no raw body is available.
        """

        raise NotImplementedError

    def refund(self, *, payment, amount, reason: str = "") -> RefundResult:
        """Return a refund result. Providers without API refunds return manual."""

        return RefundResult(message="This provider requires a manual refund.")

