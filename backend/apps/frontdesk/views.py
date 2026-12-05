from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from django.utils.decorators import method_decorator
from rest_framework.views import APIView

from apps.accounts.permissions import CanAccessFrontDesk, CanConfirmBankTransfer
from apps.bookings.models import Booking
from apps.common.models import HotelSetting

from .models import DeskAction
from .services import (
    ActionError,
    apply_action,
    bank_transfer_queue,
    escalate_overdue_items,
    frontdesk_queue,
    recent_activity,
)

# A booking is "new" for the first ten minutes after it is placed, whether or
# not the front desk has already acted on it.
NEW_BOOKING_ALERT_MINUTES = 10


class DeskActionRequestSerializer(serializers.Serializer):
    entity_type = serializers.ChoiceField(choices=DeskAction.Entity.choices)
    entity_id = serializers.IntegerField(min_value=1)
    action = serializers.ChoiceField(choices=("confirm", "decline", "undo"))
    bank_reference = serializers.CharField(max_length=120, required=False, allow_blank=True)
    amount = serializers.IntegerField(min_value=1, required=False)


class DeskActionSerializer(serializers.ModelSerializer):
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = DeskAction
        fields = (
            "id",
            "entity_type",
            "entity_id",
            "action",
            "previous_status",
            "new_status",
            "actor_name",
            "undo_deadline",
            "undone_at",
            "created_at",
        )

    def get_actor_name(self, obj) -> str:
        return obj.actor.get_full_name() if obj.actor else "System"


class QueueItemSerializer(serializers.Serializer):
    entity_type = serializers.CharField()
    id = serializers.IntegerField()
    reference = serializers.CharField()
    guest_name = serializers.CharField()
    phone = serializers.CharField()
    summary = serializers.CharField()
    amount = serializers.IntegerField(allow_null=True)
    status = serializers.CharField()
    payment_status = serializers.CharField()
    created_at = serializers.DateTimeField()
    deadline_at = serializers.DateTimeField()
    seconds_remaining = serializers.IntegerField()
    overdue = serializers.BooleanField()
    actions = serializers.ListField(child=serializers.CharField())


class QueueResponseSerializer(serializers.Serializer):
    generated_at = serializers.DateTimeField()
    target_minutes = serializers.IntegerField()
    escalate_minutes = serializers.IntegerField()
    undo_seconds = serializers.IntegerField()
    new_booking_count = serializers.IntegerField()
    new_booking_window_minutes = serializers.IntegerField()
    items = QueueItemSerializer(many=True)


class ActivityRowSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    entity_type = serializers.CharField()
    entity_id = serializers.IntegerField()
    action = serializers.CharField()
    previous_status = serializers.CharField()
    new_status = serializers.CharField()
    actor = serializers.CharField()
    created_at = serializers.DateTimeField()
    undone_at = serializers.DateTimeField(allow_null=True)


class ActivityResponseSerializer(serializers.Serializer):
    results = ActivityRowSerializer(many=True)


class EscalateResponseSerializer(serializers.Serializer):
    escalated = serializers.IntegerField()


class BankQueueItemSerializer(serializers.Serializer):
    payment_public_id = serializers.UUIDField()
    payment_reference = serializers.CharField()
    booking_reference = serializers.CharField()
    guest_name = serializers.CharField()
    phone = serializers.CharField()
    amount = serializers.IntegerField()
    currency = serializers.CharField()
    provider_reference = serializers.CharField(allow_blank=True)
    status = serializers.CharField()
    requires_review = serializers.BooleanField()
    review_reason = serializers.CharField(allow_blank=True)
    hold_expires_at = serializers.DateTimeField(allow_null=True)
    seconds_left = serializers.IntegerField(allow_null=True)
    overdue = serializers.BooleanField()
    proof_count = serializers.IntegerField()
    latest_proof_at = serializers.DateTimeField(allow_null=True)
    target_minutes = serializers.IntegerField()


class BankQueueResponseSerializer(serializers.Serializer):
    generated_at = serializers.DateTimeField()
    items = BankQueueItemSerializer(many=True)


@extend_schema(tags=["front desk"])
class FrontDeskQueueView(APIView):
    permission_classes = [CanAccessFrontDesk]

    @extend_schema(responses=QueueResponseSerializer)
    def get(self, request):
        settings_obj = HotelSetting.load()
        items = frontdesk_queue()
        now = timezone.now()
        new_booking_cutoff = now - timedelta(minutes=NEW_BOOKING_ALERT_MINUTES)
        new_booking_count = Booking.objects.filter(
            created_at__gte=new_booking_cutoff
        ).count()
        return Response(
            {
                "generated_at": now.isoformat(),
                "target_minutes": settings_obj.frontdesk_target_minutes,
                "escalate_minutes": settings_obj.frontdesk_escalate_minutes,
                "undo_seconds": settings_obj.frontdesk_undo_seconds,
                "new_booking_count": new_booking_count,
                "new_booking_window_minutes": NEW_BOOKING_ALERT_MINUTES,
                "items": items,
            }
        )


@extend_schema(tags=["front desk"])
class BankTransferQueueView(APIView):
    permission_classes = [CanConfirmBankTransfer]

    @extend_schema(responses=BankQueueResponseSerializer)
    def get(self, request):
        items = bank_transfer_queue()
        status_filter = (request.query_params.get("status") or "").strip().lower()
        proof_filter = (request.query_params.get("proof") or "").strip().lower()
        if status_filter == "review":
            items = [item for item in items if item["requires_review"]]
        elif status_filter == "overdue":
            items = [item for item in items if item["overdue"]]
        elif status_filter == "pending":
            items = [item for item in items if not item["requires_review"] and not item["overdue"]]
        if proof_filter == "with":
            items = [item for item in items if item["proof_count"] > 0]
        elif proof_filter == "without":
            items = [item for item in items if item["proof_count"] == 0]
        return Response({"generated_at": timezone.now().isoformat(), "items": items})


@extend_schema(tags=["front desk"], request=DeskActionRequestSerializer)
class FrontDeskActionView(APIView):
    permission_classes = [CanAccessFrontDesk]

    @extend_schema(responses=DeskActionSerializer)
    def post(self, request):
        serializer = DeskActionRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            action = apply_action(
                entity_type=data["entity_type"],
                entity_id=data["entity_id"],
                action=data["action"],
                actor=request.user,
                request_id=getattr(request, "request_id", ""),
                bank_reference=data.get("bank_reference", ""),
                amount=data.get("amount"),
            )
        except ActionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(DeskActionSerializer(action).data, status=status.HTTP_201_CREATED)


@extend_schema(tags=["front desk"])
class FrontDeskActivityView(APIView):
    permission_classes = [CanAccessFrontDesk]

    @extend_schema(
        parameters=[OpenApiParameter("limit", int, required=False)],
        responses=ActivityResponseSerializer,
    )
    def get(self, request):
        limit = min(100, max(1, int(request.query_params.get("limit", 30))))
        return Response({"results": recent_activity(limit)})


@extend_schema(tags=["front desk"])
class FrontDeskEscalateView(APIView):
    permission_classes = [CanAccessFrontDesk]

    @extend_schema(request=None, responses=EscalateResponseSerializer)
    def post(self, request):
        return Response({"escalated": escalate_overdue_items()})
