from django.conf import settings
from django.contrib.auth import views as auth_views
from django.utils import translation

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
