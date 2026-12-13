"""
Rate limiting by tier.

Every user and every API key has a tier (standard, high, unlimited); the
number of requests per minute for each tier is in settings.RATE_TIERS.
Anonymous requests are limited by IP address.
"""

from django.conf import settings
from rest_framework.throttling import SimpleRateThrottle

from .models import ApiClient


class TierRateThrottle(SimpleRateThrottle):
    scope = "tier"

    def get_rate(self):
        # The rate depends on the request, so it is chosen in allow_request.
        return None

    def allow_request(self, request, view):
        tier, identity = self._tier_and_identity(request)
        rate = settings.RATE_ANONYMOUS if tier is None else settings.RATE_TIERS.get(tier)
        if rate is None:
            return True  # unlimited

        self.rate = rate
        self.num_requests, self.duration = self.parse_rate(rate)
        self.key = self.cache_format % {"scope": self.scope, "ident": identity}
        return super().allow_request(request, view)

    def get_cache_key(self, request, view):
        return self.key

    def _tier_and_identity(self, request):
        if isinstance(request.auth, ApiClient):
            return request.auth.rate_tier, f"client-{request.auth.pk}"
        if request.user and request.user.is_authenticated:
            return request.user.rate_tier, f"user-{request.user.pk}"
        return None, f"ip-{self.get_ident(request)}"
