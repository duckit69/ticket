from django.urls import path

from . import desk_views, people_views, views, workflow_views

app_name = "web"

urlpatterns = [
    path("", views.home, name="home"),
    path("board/", views.board, name="board"),
    path("tickets/", views.ticket_list, name="list"),
    path("tickets/mine/", views.my_requests, name="my-requests"),
    path("tickets/stores/", views.my_stores, name="my-stores"),
    path("tickets/new/", views.new_ticket, name="new"),
    path("tickets/<str:public_id>/", views.ticket_detail, name="ticket"),
    path("tickets/<str:public_id>/<str:action>/", views.ticket_action, name="action"),
    path("files/<int:pk>/", views.download, name="download"),
    path("notifications/", views.notifications, name="notifications"),
    path("search/", views.search, name="search"),
    path("live/", views.live, name="live"),
    path("faq/", desk_views.faq, name="faq"),
    path("faq/<int:pk>/", desk_views.faq_article, name="faq-article"),
    path("faq/<int:pk>/solved/", desk_views.faq_solved, name="faq-solved"),
    path("stats/", desk_views.statistics, name="stats"),
    path("manage/workflows/", workflow_views.workflow_list, name="workflows"),
    path("manage/workflows/new/", workflow_views.workflow_edit, name="workflow-new"),
    path("manage/workflows/<slug:key>/", workflow_views.workflow_edit, name="workflow"),
    path("manage/<str:kind>/", desk_views.tool_list, name="tools"),
    path("manage/<str:kind>/new/", desk_views.tool_edit, name="tool-new"),
    path("manage/<str:kind>/<int:pk>/", desk_views.tool_edit, name="tool"),
    path("people/", people_views.people_list, name="people"),
    path("people/new/", people_views.person_new, name="person-new"),
    path("people/new-store/", people_views.store_new, name="store-new"),
    path("people/<int:pk>/", people_views.person_detail, name="person"),
]
