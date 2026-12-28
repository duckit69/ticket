from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.db import connection
from django.http import JsonResponse
from django.urls import include, path
from django.utils.translation import gettext_lazy as _
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.routers import SimpleRouter
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.accounts.views import LoginView, admin_login, choose_password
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

admin.site.site_header = "Tradifoot Tickets"
admin.site.site_title = "Tradifoot Tickets"
admin.site.index_title = _("Teams, people, templates and API keys")
admin.site.login = admin_login  # one sign-in page for everyone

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
    path("accounts/login/", LoginView.as_view(), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("accounts/password/", choose_password, name="choose-password"),
    path("admin/", admin.site.urls),
    path("healthz", health, name="health"),
    path("", include("apps.web.urls")),
]
