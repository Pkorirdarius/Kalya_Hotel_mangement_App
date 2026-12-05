from django.urls import path

from .views import (
    BankTransferQueueView,
    FrontDeskActionView,
    FrontDeskActivityView,
    FrontDeskEscalateView,
    FrontDeskQueueView,
)

urlpatterns = [
    path("queue/", FrontDeskQueueView.as_view(), name="frontdesk-queue"),
    path("bank-transfers/", BankTransferQueueView.as_view(), name="frontdesk-bank-transfers"),
    path("actions/", FrontDeskActionView.as_view(), name="frontdesk-action"),
    path("activity/", FrontDeskActivityView.as_view(), name="frontdesk-activity"),
    path("escalate/", FrontDeskEscalateView.as_view(), name="frontdesk-escalate"),
]
