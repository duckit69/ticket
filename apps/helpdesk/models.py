"""
Tools around tickets, owned by a department and edited by its manager:

  SavedReply   a ready-made answer the team inserts in a comment
               ("Compte créé, le mot de passe est envoyé par e-mail.")
  FaqArticle   a short answer stores read before sending a ticket
               ("Caisse bloquée : que faire ?")
"""

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import Team

DEPARTMENTS = {"kind": Team.Kind.DEPARTMENT}


class SavedReply(models.Model):
    team = models.ForeignKey(
        Team,
        on_delete=models.CASCADE,
        related_name="saved_replies",
        limit_choices_to=DEPARTMENTS,
        verbose_name=_("department"),
    )
    title = models.CharField(_("title"), max_length=80)
    body = models.TextField(
        _("text"),
        help_text=_("{requester} and {ticket} are replaced by the requester's name and number."),
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("saved reply")
        verbose_name_plural = _("saved replies")
        ordering = ["team", "title"]

    def __str__(self):
        return self.title


class FaqArticle(models.Model):
    team = models.ForeignKey(
        Team,
        on_delete=models.CASCADE,
        related_name="faq_articles",
        limit_choices_to=DEPARTMENTS,
        verbose_name=_("department"),
    )
    question = models.CharField(_("question"), max_length=160)
    answer = models.TextField(_("answer"))
    keywords = models.CharField(
        _("other words"),
        max_length=200,
        blank=True,
        help_text=_("Words people may type for this problem, e.g. caisse, TPE, bloqué"),
    )
    is_published = models.BooleanField(_("published"), default=True)
    views = models.PositiveIntegerField(default=0)
    solved = models.PositiveIntegerField(default=0, help_text="Times a store said it helped")
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("FAQ article")
        verbose_name_plural = _("FAQ articles")
        ordering = ["team", "question"]

    def __str__(self):
        return self.question
