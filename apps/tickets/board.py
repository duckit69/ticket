"""
TV board page for a department: /board/<team code>/?lang=ar

The TV logs in once with a "viewer" account of the team. The page refreshes
its content every 30 seconds without reloading (see static/tickets/board.js).

Two columns: "to take" (nobody has it yet) and "in progress".
A ticket that waited more than a day is shown in saffron ("late");
one that arrived in the last 10 minutes gets a "new" mark.
"""

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.accounts.models import Team

from .policies import can_view_board
from .views import board_data

REFRESH_SECONDS = 30
LATE_AFTER_MINUTES = 24 * 60
NEW_FOR_MINUTES = 10
MAX_LABELS_PER_COLUMN = 8  # what fits on a 1080p TV; the rest is counted


@login_required
def board_page(request, code):
    team = get_object_or_404(Team, code=code, is_active=True)
    if not can_view_board(request.user, team):
        raise Http404
    language = request.GET.get("lang") or request.user.preferred_language
    if language not in {"fr", "ar", "en"}:
        language = "fr"

    with translation.override(language):
        data = board_data(team)
        rows = [_label(row) for row in data["steps"]]
        to_take = [row for row in rows if row["claimed_by"] is None]
        in_progress = [row for row in rows if row["claimed_by"] is not None]
        return render(
            request,
            "board/board.html",
            {
                "team": data["team"],
                "to_take": to_take[:MAX_LABELS_PER_COLUMN],
                "to_take_count": len(to_take),
                "to_take_more": max(len(to_take) - MAX_LABELS_PER_COLUMN, 0),
                "in_progress": in_progress[:MAX_LABELS_PER_COLUMN],
                "in_progress_count": len(in_progress),
                "in_progress_more": max(len(in_progress) - MAX_LABELS_PER_COLUMN, 0),
                "now": timezone.localtime(),
                "language": language,
                "rtl": language == "ar",
                "sep": "، " if language == "ar" else ", ",
                "refresh": REFRESH_SECONDS,
            },
        )


def _label(row: dict) -> dict:
    minutes = _minutes_since(row["waiting_since"])
    return {
        **row,
        "waited": short_duration(minutes),
        "late": minutes >= LATE_AFTER_MINUTES,
        "new": minutes < NEW_FOR_MINUTES,
    }


def _minutes_since(moment) -> int:
    if moment is None:
        return 0
    return max(int((timezone.now() - moment).total_seconds() // 60), 0)


def short_duration(minutes: int) -> str:
    """12 min, 3 h 05, 2 j – short enough to read from across the room."""
    if minutes < 60:
        return _("%(minutes)d min") % {"minutes": minutes}
    if minutes < 24 * 60:
        return _("%(hours)d h %(minutes)02d") % {"hours": minutes // 60, "minutes": minutes % 60}
    return _("%(days)d d") % {"days": minutes // (24 * 60)}
