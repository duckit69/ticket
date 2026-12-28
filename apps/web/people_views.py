"""
People and stores, for HR managers and super admins (see apps.accounts.people).

The rules live in apps.accounts.people; these views only show forms and messages.
A temporary password is shown once, on the page that answers the form, and never
stored in clear or sent anywhere else.
"""

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.accounts import people
from apps.accounts.models import Membership, Team, User

ROLE_CHOICES = Membership.Role.choices


def _teams():
    return Team.objects.filter(is_active=True).order_by("kind", "name")


class PersonForm(forms.Form):
    first_name = forms.CharField(label=gettext_lazy("First name"), max_length=150)
    last_name = forms.CharField(label=gettext_lazy("Last name"), max_length=150)
    email = forms.EmailField(label=gettext_lazy("Email"), required=False)
    username = forms.CharField(
        label=gettext_lazy("Username"),
        max_length=150,
        required=False,
        help_text=gettext_lazy("Leave empty to use first letter + last name, e.g. l.benali."),
    )
    team = forms.ModelChoiceField(label=gettext_lazy("Team"), queryset=Team.objects.none())
    role = forms.ChoiceField(
        label=gettext_lazy("Role"), choices=ROLE_CHOICES, initial=Membership.Role.MEMBER
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["team"].queryset = _teams()


class StoreForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Store name"), max_length=120)
    email = forms.EmailField(
        label=gettext_lazy("Store mailbox"),
        help_text=gettext_lazy("Shared by the store; the part before @ becomes its username."),
    )
    code = forms.CharField(
        label=gettext_lazy("Cegid code"),
        max_length=20,
        required=False,
        help_text=gettext_lazy("Optional: a temporary code is given until the real one is known."),
    )
    supervisor = forms.ModelChoiceField(
        label=gettext_lazy("Area manager"), queryset=User.objects.none(), required=False
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["supervisor"].queryset = people.supervisors()


class DetailsForm(forms.Form):
    first_name = forms.CharField(label=gettext_lazy("First name"), max_length=150)
    last_name = forms.CharField(label=gettext_lazy("Last name"), max_length=150, required=False)
    email = forms.EmailField(label=gettext_lazy("Email"), required=False)


def _allowed(request):
    if not people.can_manage_people(request.user):
        raise PermissionDenied


def _show_password(request, person, password, *, store=None):
    """The only time the temporary password is visible."""
    response = render(
        request,
        "web/people/password_once.html",
        {"person": person, "password": password, "store": store, "section": "people"},
    )
    response["Cache-Control"] = "no-store"
    return response


@login_required
def people_list(request):
    _allowed(request)
    found = User.objects.prefetch_related(
        Prefetch("memberships", queryset=Membership.objects.select_related("team"))
    ).order_by("-is_active", "first_name", "last_name")
    text = request.GET.get("q", "").strip()
    if text:
        found = found.filter(
            Q(first_name__icontains=text)
            | Q(last_name__icontains=text)
            | Q(username__icontains=text)
            | Q(email__icontains=text)
        )
    team = request.GET.get("team", "")
    if team:
        found = found.filter(memberships__team__code=team)
    kind = request.GET.get("kind", "")
    if kind in Team.Kind.values:
        found = found.filter(memberships__team__kind=kind)
    page = Paginator(found.distinct(), 50).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    return render(
        request,
        "web/people/list.html",
        {
            "page": page,
            "teams": _teams(),
            "chosen": {"q": text, "team": team, "kind": kind},
            "query": query.urlencode(),
            "section": "people",
        },
    )


@login_required
def person_new(request):
    _allowed(request)
    form = PersonForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        username = data["username"] or people.suggest_username(
            data["first_name"], data["last_name"]
        )
        try:
            person, password = people.create_person(
                request.user,
                first_name=data["first_name"],
                last_name=data["last_name"],
                username=username,
                email=data["email"],
                team=data["team"],
                role=data["role"],
            )
        except people.PeopleError as error:
            form.add_error(None, str(error))
        else:
            return _show_password(request, person, password)
    return render(
        request,
        "web/people/form.html",
        {"form": form, "title": _("Add a person"), "section": "people"},
    )


@login_required
def store_new(request):
    _allowed(request)
    form = StoreForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            store, account, password = people.create_store(
                request.user,
                name=data["name"],
                email=data["email"],
                code=data["code"],
                supervisor=data["supervisor"],
            )
        except people.PeopleError as error:
            form.add_error(None, str(error))
        else:
            return _show_password(request, account, password, store=store)
    return render(
        request,
        "web/people/form.html",
        {"form": form, "title": _("Add a store"), "store_form": True, "section": "people"},
    )


@login_required
def person_detail(request, pk: int):
    _allowed(request)
    person = get_object_or_404(User, pk=pk)
    editable = people.can_edit(request.user, person)
    details = DetailsForm(
        request.POST if request.POST.get("action") == "details" else None,
        initial={
            "first_name": person.first_name,
            "last_name": person.last_name,
            "email": person.email,
        },
    )
    if request.method == "POST":
        if not editable:
            raise PermissionDenied
        try:
            answer = _act(request, person, details)
        except people.PeopleError as error:
            messages.error(request, str(error))
        else:
            if answer is not None:
                return answer
            return redirect("web:person", pk=person.pk)
    memberships = person.memberships.select_related("team").order_by("team__kind", "team__name")
    return render(
        request,
        "web/people/detail.html",
        {
            "person": person,
            "editable": editable,
            "details": details,
            "memberships": memberships,
            "other_teams": _teams().exclude(memberships__user=person),
            "roles": ROLE_CHOICES,
            "section": "people",
        },
    )


def _act(request, person: User, details: DetailsForm):
    """One form on the page was sent; returns a response only for the password page."""
    action = request.POST.get("action")
    actor = request.user
    if action == "details":
        if not details.is_valid():
            raise people.PeopleError(_("Check the name and email."))
        people.update_person(actor, person, **details.cleaned_data)
        messages.success(request, _("Saved."))
    elif action in ("role", "add-team"):
        team = get_object_or_404(Team, pk=request.POST.get("team"))
        people.set_membership(actor, person, team, request.POST.get("role", ""))
        messages.success(request, _("Saved."))
    elif action == "remove-team":
        team = get_object_or_404(Team, pk=request.POST.get("team"))
        people.remove_membership(actor, person, team)
        messages.success(request, _("Removed from %(team)s.") % {"team": team.name})
    elif action in ("deactivate", "activate"):
        people.set_active(actor, person, action == "activate")
        if action == "activate":
            messages.success(request, _("The account is active again."))
        else:
            messages.success(request, _("The account is deactivated: it can no longer sign in."))
    elif action == "password":
        return _show_password(request, person, people.reset_password(actor, person))
    else:
        raise people.PeopleError(_("Unknown action."))
    return None
