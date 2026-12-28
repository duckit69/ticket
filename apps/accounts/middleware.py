"""After signing in with a temporary password, a person first chooses their own."""

from django.shortcuts import redirect
from django.urls import Resolver404, resolve, reverse


class ChoosePasswordMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if (
            user is not None
            and user.is_authenticated
            and user.must_change_password
            and not self._allowed(request.path)
        ):
            return redirect("choose-password")
        return self.get_response(request)

    @staticmethod
    def _allowed(path: str) -> bool:
        # the page itself, signing out, static files, and the API (apps use keys or tokens)
        open_paths = (reverse("choose-password"), reverse("logout"), "/static/", "/api/", "/health")
        return path.startswith(open_paths)


class TvScreenOnlyMiddleware:
    """
    A TV account (only "viewer" memberships) sees its department's TV page and nothing
    else: signing in, or opening any other page, leads to /board/<team>/.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and not user.is_superuser:
            board = tv_board_of(user)
            if board and not self._allowed(request):
                return redirect("board", code=board)
        return self.get_response(request)

    @staticmethod
    def _allowed(request) -> bool:
        if request.path.startswith(("/static/", "/healthz")):
            return True
        try:
            match = resolve(request.path_info)
        except Resolver404:
            return False
        # "board" = the TV page itself; "web:live" = its "anything new?" check
        return match.view_name in {"board", "web:live", "logout", "choose-password"}


def tv_board_of(user) -> str | None:
    """The team code of a TV account, or None for everyone else."""
    from .models import Membership

    roles = list(Membership.objects.filter(user=user).values_list("role", "team__code"))
    if roles and all(role == Membership.Role.VIEWER for role, _ in roles):
        return roles[0][1]
    return None
