"""Financial records are read-only in admin.

Corrections happen through audited refund/adjustment services, never by editing
a Payment, Refund or PaymentEvent row. This keeps the finance trail intact even
for staff with Django superuser access.
"""

from django.contrib import admin

from .models import Payment, PaymentEvent, PaymentWebhookEvent, Refund


class ReadOnlyFinancialAdmin(admin.ModelAdmin):
    """Base class for immutable financial records."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        return tuple(
            field.name
            for field in self.model._meta.get_fields()
            if getattr(field, "concrete", False) or getattr(field, "many_to_many", False)
        )


@admin.register(Payment)
class PaymentAdmin(ReadOnlyFinancialAdmin):
    list_display = (
        "reference",
        "public_id",
        "provider",
        "purpose",
        "amount",
        "status",
        "booking",
        "requires_review",
        "paid_at",
        "created_at",
    )
    list_filter = ("provider", "status", "purpose", "requires_review")
    search_fields = (
        "reference",
        "public_id",
        "provider_reference",
        "checkout_request_id",
        "booking__reference",
    )


@admin.register(Refund)
class RefundAdmin(ReadOnlyFinancialAdmin):
    list_display = (
        "reference",
        "payment",
        "amount",
        "currency",
        "status",
        "initiated_by",
        "created_at",
    )
    list_filter = ("status", "currency")
    search_fields = ("reference", "payment__reference", "provider_reference")


@admin.register(PaymentEvent)
class PaymentEventAdmin(ReadOnlyFinancialAdmin):
    list_display = (
        "created_at",
        "event_type",
        "payment",
        "from_status",
        "to_status",
        "actor",
        "request_id",
    )
    list_filter = ("event_type", "to_status")
    search_fields = (
        "payment__reference",
        "reason",
        "request_id",
        "actor__username",
    )


@admin.register(PaymentWebhookEvent)
class PaymentWebhookEventAdmin(ReadOnlyFinancialAdmin):
    list_display = (
        "provider",
        "event_id",
        "processed",
        "signature_valid",
        "received_at",
    )
    list_filter = ("provider", "processed", "signature_valid")
    search_fields = ("event_id",)
