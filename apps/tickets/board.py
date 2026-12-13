"""
TV board page for a department: /board/<team code>/?lang=ar

The TV logs in once with a "viewer" account of the team; the page reloads
itself every 30 seconds.
"""

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.utils import translation

from apps.accounts.models import Team

from .policies import can_view_board
from .views import board_data

REFRESH_SECONDS = 30


@login_required
def board_page(request, code):
    team = get_object_or_404(Team, code=code, is_active=True)
    if not can_view_board(request.user, team):
        raise Http404
    language = request.GET.get("lang") or request.user.preferred_language
    if language not in {"fr", "ar", "en"}:
        language = "fr"
    with translation.override(language):
        return render(
            request,
            "board/board.html",
            {
                **board_data(team),
                "language": language,
                "rtl": language == "ar",
                "refresh": REFRESH_SECONDS,
            },
        )
