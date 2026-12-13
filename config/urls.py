from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.db import connection
from django.http import JsonResponse
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.routers import SimpleRouter
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.notifications.views import MarkReadView, NotificationListView
from apps.tickets.board import board_page
from apps.tickets.views import (
    BoardView,
    EventFeedView,
    MeView,
    MyQueueView,
    TeamListView,
    TicketTypeListView,
    TicketViewSet,
)

router = SimpleRouter()
router.register("tickets", TicketViewSet, basename="ticket")


def health(request):
    """For Docker and the deploy script: 200 if the app and the database answer."""
    connection.ensure_connection()
    return JsonResponse({"status": "ok"})


api_v1 = [
    path("auth/token/", TokenObtainPairView.as_view(), name="token"),
    path("auth/token/refresh/", TokenRefreshView.as_view(), name="token-refresh"),
    path("me/", MeView.as_view(), name="me"),
    path("teams/", TeamListView.as_view(), name="teams"),
    path("ticket-types/", TicketTypeListView.as_view(), name="ticket-types"),
    path("queue/", MyQueueView.as_view(), name="queue"),
    path("events/", EventFeedView.as_view(), name="events"),
    path("boards/<str:code>/", BoardView.as_view(), name="board-api"),
    path("notifications/", NotificationListView.as_view(), name="notifications"),
    path("notifications/read-all/", MarkReadView.as_view(), name="notifications-read-all"),
    path("notifications/<int:pk>/read/", MarkReadView.as_view(), name="notification-read"),
    path("", include(router.urls)),
]

urlpatterns = [
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
    path("api/<str:version>/", include(api_v1)),
    path("board/<str:code>/", board_page, name="board"),
    path("accounts/login/", auth_views.LoginView.as_view(), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("admin/", admin.site.urls),
    path("healthz", health, name="health"),
]
