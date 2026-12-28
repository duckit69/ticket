"""
People and where they belong.

- A **User** is a person (or a service account used by another app).
  Super admins are users with `is_superuser`; give them separate accounts.
- A **Team** is a department (HR, IT...) or a store. Stores use their Cegid
  store code as `code`, so other apps can join on it.
- A **Membership** says that a user belongs to a team and with which role:
  manager (assigns, skips, sees everything sent to the team),
  member (picks tickets from the queue) or viewer (TV screens: read only).
"""

import hashlib
import secrets

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class RateTier(models.TextChoices):
    STANDARD = "standard", _("Standard")
    HIGH = "high", _("High")
    UNLIMITED = "unlimited", _("Unlimited")


class User(AbstractUser):
    rate_tier = models.CharField(max_length=20, choices=RateTier.choices, default=RateTier.STANDARD)
    preferred_language = models.CharField(max_length=5, default="fr")
    # HR's staff number (matricule, e.g. P0472): finds the person again on the next import
    employee_id = models.CharField(_("staff number"), max_length=20, blank=True, db_index=True)
    # set with a temporary password: the person chooses their own at the next sign-in
    must_change_password = models.BooleanField(default=False)

    def __str__(self):
        return self.get_full_name() or self.username


class Team(models.Model):
    class Kind(models.TextChoices):
        DEPARTMENT = "department", _("Department")
        STORE = "store", _("Store")

    code = models.CharField(
        max_length=20, unique=True, help_text="Cegid store code for stores, e.g. 011; HR, IT..."
    )
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    is_active = models.BooleanField(default=True)
    supervisor = models.ForeignKey(
        "User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="supervised_stores",
        help_text=_("Stores only: the area manager who follows this store's tickets."),
    )

    class Meta:
        verbose_name = _("team")
        verbose_name_plural = _("teams")
        ordering = ["kind", "code"]

    def __str__(self):
        return f"{self.code} – {self.name}"

    @property
    def is_store(self) -> bool:
        return self.kind == self.Kind.STORE


class Membership(models.Model):
    class Role(models.TextChoices):
        MANAGER = "manager", _("Manager")
        MEMBER = "member", _("Member")
        VIEWER = "viewer", _("Viewer (TV screen)")

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="memberships")
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.MEMBER)

    class Meta:
        verbose_name = _("membership")
        verbose_name_plural = _("memberships")
        constraints = [
            models.UniqueConstraint(fields=["user", "team"], name="one_membership_per_team")
        ]

    def __str__(self):
        return f"{self.user} in {self.team.code} ({self.role})"


class ApiClient(models.Model):
    """
    An app that calls the API with a key instead of a login.

    The key is shown once when created; only its SHA-256 hash is stored.
    The app acts as its `service_user`, so it has exactly the rights of that
    user's memberships, further limited by `scopes`.
    """

    class Scope(models.TextChoices):
        TICKETS_READ = "tickets:read", "tickets:read"
        TICKETS_WRITE = "tickets:write", "tickets:write"
        EVENTS_READ = "events:read", "events:read"

    name = models.CharField(max_length=100, unique=True)
    service_user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="api_clients")
    key_prefix = models.CharField(max_length=12, unique=True, editable=False)
    key_hash = models.CharField(max_length=64, editable=False)
    scopes = models.JSONField(default=list, help_text='e.g. ["tickets:read", "events:read"]')
    rate_tier = models.CharField(max_length=20, choices=RateTier.choices, default=RateTier.STANDARD)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = _("API client")
        verbose_name_plural = _("API clients")

    def __str__(self):
        return self.name

    @staticmethod
    def hash_secret(secret: str) -> str:
        return hashlib.sha256(secret.encode()).hexdigest()

    def issue_key(self) -> str:
        """Create a new key, store its hash, and return the full key (show it once)."""
        self.key_prefix = secrets.token_hex(4)
        secret = secrets.token_urlsafe(32)
        self.key_hash = self.hash_secret(secret)
        return f"{self.key_prefix}.{secret}"

    def matches(self, secret: str) -> bool:
        return secrets.compare_digest(self.key_hash, self.hash_secret(secret))

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes

    def mark_used(self):
        ApiClient.objects.filter(pk=self.pk).update(last_used_at=timezone.now())
