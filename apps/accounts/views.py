from django.conf import settings
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.views import redirect_to_login
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext as _

LANGUAGES = {code for code, _ in settings.LANGUAGES}


class LoginView(auth_views.LoginView):
    """Django's sign-in page, plus ?lang=fr|ar|en remembered in a cookie."""

    def dispatch(self, request, *args, **kwargs):
        language = request.GET.get("lang")
        if language not in LANGUAGES:
            return super().dispatch(request, *args, **kwargs)
        translation.activate(language)
        request.LANGUAGE_CODE = language
        response = super().dispatch(request, *args, **kwargs)
        response.set_cookie(settings.LANGUAGE_COOKIE_NAME, language, samesite="Lax")
        return response


def admin_login(request, extra_context=None):
    """
    The admin has no sign-in page of its own: everyone signs in at the same page,
    then sees what their role allows. Settings (the admin) are for super admins.
    """
    next_url = request.GET.get("next") or reverse("admin:index")
    if request.user.is_authenticated:
        # signed in, but not allowed in the admin: back to the app, not to a sign-in loop
        messages.error(request, _("Settings are for super admins only."))
        return redirect("web:home")
    return redirect_to_login(next_url, login_url=reverse("login"))


@login_required
def choose_password(request):
    """Choose your own password: required after a temporary one, possible any time."""
    form = SetPasswordForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save(commit=False)
        user.must_change_password = False
        user.save()
        update_session_auth_hash(request, user)  # stay signed in
        messages.success(request, _("Your password is saved."))
        return redirect("web:home")
    return render(
        request,
        "registration/choose_password.html",
        {"form": form, "required": request.user.must_change_password},
    )
