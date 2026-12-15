from django.urls import path

from . import views

app_name = "web"

urlpatterns = [
    path("", views.home, name="home"),
    path("board/", views.board, name="board"),
    path("tickets/", views.ticket_list, name="list"),
    path("tickets/mine/", views.my_requests, name="my-requests"),
    path("tickets/new/", views.new_ticket, name="new"),
    path("tickets/<str:public_id>/", views.ticket_detail, name="ticket"),
    path("tickets/<str:public_id>/<str:action>/", views.ticket_action, name="action"),
    path("files/<int:pk>/", views.download, name="download"),
    path("notifications/", views.notifications, name="notifications"),
    path("search/", views.search, name="search"),
]
