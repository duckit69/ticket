"""
API key login for other apps.

Header:  Authorization: Api-Key <prefix>.<secret>
On success request.user is the client's service user and request.auth is the ApiClient.
"""

from rest_framework import authentication, exceptions

from .models import ApiClient

KEYWORD = "Api-Key"


class ApiKeyAuthentication(authentication.BaseAuthentication):
    def authenticate(self, request):
        header = authentication.get_authorization_header(request).decode()
        if not header.startswith(f"{KEYWORD} "):
            return None  # not ours: let the other authenticators try

        prefix, _, secret = header[len(KEYWORD) + 1 :].strip().partition(".")
        client = (
            ApiClient.objects.select_related("service_user")
            .filter(key_prefix=prefix, is_active=True)
            .first()
        )
        if client is None or not secret or not client.matches(secret):
            raise exceptions.AuthenticationFailed("Invalid API key.")
        if not client.service_user.is_active:
            raise exceptions.AuthenticationFailed("The service account is disabled.")

        client.mark_used()
        return client.service_user, client

    def authenticate_header(self, request):
        return KEYWORD
