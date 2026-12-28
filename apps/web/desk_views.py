"""
Help desk tools in the web app: FAQ for everyone, and for department managers
saved replies, FAQ editing, statistics and workflows (see workflow_views.py).
"""

import unicodedata

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import F, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_POST

from apps.helpdesk import stats
from apps.helpdesk.access import is_department_manager, managed_departments
from apps.helpdesk.models import FaqArticle, SavedReply

PERIODS = (7, 30, 90)


def _manager_only(request):
    if not is_department_manager(request.user):
        raise PermissionDenied


def plain(text: str) -> str:
    """Lower case without accents, for searching: "Caisse bloquée" -> "caisse bloquee"."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


# --- FAQ for everyone -----------------------------------------------------------


@login_required
def faq(request):
    articles = FaqArticle.objects.filter(is_published=True, team__is_active=True).select_related(
        "team"
    )
    query = request.GET.get("q", "").strip()
    if query:
        words = plain(query).split()
        articles = [
            a
            for a in articles
            if all(w in plain(f"{a.question} {a.keywords} {a.answer}") for w in words)
        ]
    groups = {}
    for article in articles:
        groups.setdefault(article.team, []).append(article)
    return render(
        request,
        "web/faq.html",
        {
            "groups": sorted(groups.items(), key=lambda g: g[0].name),
            "query": query,
            "section": "faq",
        },
    )


@login_required
def faq_article(request, pk):
    article = get_object_or_404(FaqArticle, pk=pk, is_published=True)
    FaqArticle.objects.filter(pk=pk).update(views=F("views") + 1)
    return render(request, "web/faq_article.html", {"article": article, "section": "faq"})


@login_required
@require_POST
def faq_solved(request, pk):
    FaqArticle.objects.filter(pk=pk, is_published=True).update(solved=F("solved") + 1)
    messages.success(request, _("Good news. Thank you for telling us."))
    return redirect("web:faq")


def faq_suggestions() -> list[dict]:
    """What the new-ticket page searches as the title is typed (small: questions only)."""
    return [
        {
            "id": a.pk,
            "q": a.question,
            "words": plain(f"{a.question} {a.keywords}"),
            "team": a.team.name,
        }
        for a in FaqArticle.objects.filter(is_published=True, team__is_active=True).select_related(
            "team"
        )
    ]


# --- Saved replies and FAQ editing ------------------------------------------------


class _TeamForm(forms.ModelForm):
    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["team"].queryset = managed_departments(user).order_by("name")
        self.fields["team"].empty_label = None


class SavedReplyForm(_TeamForm):
    class Meta:
        model = SavedReply
        fields = ["team", "title", "body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 6})}


class FaqForm(_TeamForm):
    class Meta:
        model = FaqArticle
        fields = ["team", "question", "answer", "keywords", "is_published"]
        widgets = {"answer": forms.Textarea(attrs={"rows": 10})}


KINDS = {
    "replies": {
        "model": SavedReply,
        "form": SavedReplyForm,
        "title": gettext_lazy("Saved replies"),
        "intro": gettext_lazy(
            "Answers your team sends often. On a ticket, pick one to insert it in the comment."
        ),
        "new": gettext_lazy("New saved reply"),
        "section": "replies",
    },
    "faq": {
        "model": FaqArticle,
        "form": FaqForm,
        "title": gettext_lazy("FAQ articles"),
        "intro": gettext_lazy(
            "Short answers stores read before sending a ticket. They also appear while a "
            "store types the title of a new ticket."
        ),
        "new": gettext_lazy("New article"),
        "section": "faq-edit",
    },
}


def _kind(kind):
    if kind not in KINDS:
        raise Http404
    return KINDS[kind]


@login_required
def tool_list(request, kind):
    _manager_only(request)
    spec = _kind(kind)
    items = (
        spec["model"]
        .objects.filter(team__in=managed_departments(request.user))
        .select_related("team", "updated_by")
    )
    query = request.GET.get("q", "").strip()
    if query:
        text_field = "title" if kind == "replies" else "question"
        items = items.filter(Q(**{f"{text_field}__icontains": query}))
    return render(
        request,
        "web/manage/tool_list.html",
        {"kind": kind, "spec": spec, "items": items, "query": query, "section": spec["section"]},
    )


@login_required
def tool_edit(request, kind, pk=None):
    _manager_only(request)
    spec = _kind(kind)
    item = None
    if pk is not None:
        item = get_object_or_404(spec["model"], pk=pk, team__in=managed_departments(request.user))
    form = spec["form"](request.POST or None, instance=item, user=request.user)
    if request.method == "POST":
        if request.POST.get("delete") and item is not None:
            item.delete()
            messages.success(request, _("Deleted."))
            return redirect("web:tools", kind=kind)
        if form.is_valid():
            saved = form.save(commit=False)
            saved.updated_by = request.user
            saved.save()
            messages.success(request, _("Saved."))
            return redirect("web:tools", kind=kind)
    return render(
        request,
        "web/manage/tool_edit.html",
        {"kind": kind, "spec": spec, "form": form, "item": item, "section": spec["section"]},
    )


# --- Statistics -------------------------------------------------------------------


@login_required
def statistics(request):
    _manager_only(request)
    try:
        days = int(request.GET.get("days", 30))
    except ValueError:
        days = 30
    if days not in PERIODS:
        days = 30
    departments = managed_departments(request.user).order_by("name")
    chosen = request.GET.get("team", "")
    if chosen:
        departments = departments.filter(code=chosen)
    numbers = stats.compute(departments, days)
    busiest = numbers["busiest"] or 1
    slowest = max((d["average"] or 0 for d in numbers["departments"]), default=0) or 1
    for row in numbers["departments"]:
        row["bar"] = round(100 * (row["average"] or 0) / slowest)
    most = max((s["count"] for s in numbers["stores"]), default=0) or 1
    for row in numbers["stores"]:
        row["bar"] = round(100 * row["count"] / most)
    return render(
        request,
        "web/stats.html",
        {
            **numbers,
            "by_day": [(day, n, round(100 * n / busiest)) for day, n in numbers["by_day"]],
            "periods": PERIODS,
            "all_departments": managed_departments(request.user).order_by("name"),
            "chosen": chosen,
            "section": "stats",
        },
    )
