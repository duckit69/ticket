from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.tickets.pagination import StandardPagination

from .messages import describe
from .models import Notification


def _as_json(notification: Notification) -> dict:
    event = notification.event
    return {
        "id": notification.pk,
        "ticket": event.ticket.public_id,
        "type": event.type,
        "message": describe(event),
        "is_read": notification.is_read,
        "created_at": notification.created_at,
    }


class NotificationListView(APIView):
    """My notifications, newest first. ?unread=true for unread only. Text in my language."""

    @extend_schema(responses=None)
    def get(self, request, version):
        notifications = request.user.notifications.select_related(
            "event__ticket", "event__step__team", "event__step__user"
        )
        if request.query_params.get("unread") == "true":
            notifications = notifications.filter(is_read=False)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(notifications, request, view=self)
        return paginator.get_paginated_response([_as_json(n) for n in page])


class MarkReadView(APIView):
    """POST /notifications/<id>/read/   or   /notifications/read-all/"""

    @extend_schema(request=None, responses=None)
    def post(self, request, version, pk=None):
        notifications = request.user.notifications.filter(is_read=False)
        if pk is not None:
            get_object_or_404(request.user.notifications, pk=pk)
            notifications = notifications.filter(pk=pk)
        updated = notifications.update(is_read=True)
        return Response({"marked_read": updated})
