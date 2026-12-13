"""
Scopes for API keys.

People logged in with JWT or a session are not limited by scopes (their
memberships decide what they can do). Apps using an API key also need the
scope that matches the request:
  - reading anything        -> tickets:read
  - changing anything       -> tickets:write
  - the integration feed    -> events:read   (views set `required_scope`)
"""

from rest_framework.permissions import SAFE_METHODS, BasePermission

from .models import ApiClient


class HasApiScope(BasePermission):
    message = "This API key does not have the scope needed for this request."

    def has_permission(self, request, view):
        client = request.auth
        if not isinstance(client, ApiClient):
            return True
        return client.has_scope(self.scope_for(request, view))

    @staticmethod
    def scope_for(request, view) -> str:
        explicit = getattr(view, "required_scope", None)
        if explicit:
            return explicit
        if request.method in SAFE_METHODS:
            return ApiClient.Scope.TICKETS_READ
        return ApiClient.Scope.TICKETS_WRITE
