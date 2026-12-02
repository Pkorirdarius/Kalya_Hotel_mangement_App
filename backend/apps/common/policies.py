"""Guest-facing policy text generated from configurable hotel settings.

Both the booking sidebar and the public policy page read from these helpers so
the cancellation wording, cutoff and refund percentages cannot drift apart.
"""

from __future__ import annotations

LATE_CANCELLATION_REFUND_PERCENT = 50


def _hours(cutoff_hours: int | None) -> int:
    return int(cutoff_hours or 24)


def cancellation_notice(cutoff_hours: int | None = 24, language: str = "en") -> str:
    """Short, fully-punctuated notice shown next to a booking quote."""

    hours = _hours(cutoff_hours)
    if language == "sw":
        return (
            f"Kughairi bila malipo hadi saa {hours} kabla ya kuingia. "
            f"Ndani ya saa {hours} ukiwajulisha: "
            f"{LATE_CANCELLATION_REFUND_PERCENT}% ya kiasi ulicholipa "
            "hurejeshwa. Usipofika: hakuna kurejeshewa."
        )
    return (
        f"Free cancellation until {hours} hours before check-in. "
        f"Within {hours} hours with notice: "
        f"{LATE_CANCELLATION_REFUND_PERCENT}% of the amount paid is refunded. "
        "No-show: no refund."
    )


def cancellation_policy_body(
    cutoff_hours: int | None = 24, language: str = "en"
) -> str:
    """Full policy page body, generated from the same cutoff and percentages."""

    hours = _hours(cutoff_hours)
    if language == "sw":
        return (
            f"Ghairi zaidi ya saa {hours} kabla ya kuingia: kughairi bila malipo "
            "na kurejeshewa kiasi chote ulicholipa.\n\n"
            f"Ghairi ndani ya saa {hours} kabla ya kuingia na uwajulishe "
            f"mapokezi: {LATE_CANCELLATION_REFUND_PERCENT}% ya jumla ya kiasi "
            "ulicholipa hurejeshwa.\n\n"
            "Usipofika (no-show): hakuna kurejeshewa pesa. Hii inatumika hata "
            "ukiwa umetujulisha kuwa hutafika.\n\n"
            "Mapokezi hushughulikia kurejesha pesa kwa njia ya malipo uliyotumia "
            "ulipoweka nafasi. Wasiliana nasi ikiwa unataka kubadilisha tarehe "
            "badala ya kughairi."
        )
    return (
        f"Cancel more than {hours} hours before check-in: free cancellation and "
        "a full refund of the amount paid.\n\n"
        f"Cancel within {hours} hours before check-in and tell the front desk: "
        f"{LATE_CANCELLATION_REFUND_PERCENT}% of the total amount paid is "
        "refunded.\n\n"
        "No-show: if you do not arrive, there is no refund. This also applies "
        "when you have told us that you will not arrive.\n\n"
        "Refunds are handled by the front desk using the payment method from "
        "your booking. Contact us if you need to change dates instead of "
        "cancelling."
    )


__all__ = [
    "LATE_CANCELLATION_REFUND_PERCENT",
    "cancellation_notice",
    "cancellation_policy_body",
]
