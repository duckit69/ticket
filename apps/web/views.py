"""
The web app people use every day: board, list, ticket page, new ticket.

Like the API, these views hold no business rules: every change goes through
apps/tickets/services.py, every permission through apps/tickets/policies.py.
A failed action (not allowed, already taken...) comes back as a message on the page.
"""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop
from django.views.decorators.http import require_POST

from apps.accounts.models import Membership, Team, User
from apps.notifications.messages import describe
from apps.tickets import policies, services
from apps.tickets.attachments import ACCEPT
from apps.tickets.downloads import attachment_for, file_response
from apps.tickets.errors import TicketError
from apps.tickets.filters import TicketFilter
from apps.tickets.models import Ticket, TicketStatus, TicketStep
from apps.tickets.queries import handled_ids, is_handler, visible_tickets
from apps.workflows.models import WorkflowTemplate

from .activity import activity_for
from .forms import read_step_data, read_targets

Role = Membership.Role
State = TicketStep.State
RECENT_DAYS = 7
SORTS = {
    "updated": "-updated_at",
    "oldest": "updated_at",
    "created": "-created_at",
    "number": "-public_id",
}


# --- Landing ----------------------------------------------------------------


@login_required
def home(request):
    """Department people land on their board; store managers on their requests."""
    if _board_teams(request.user).filter(kind=Team.Kind.DEPARTMENT).exists():
        return redirect("web:board")
    return redirect("web:my-requests")


# --- Board (kanban) ---------------------------------------------------------


@login_required
def board(request):
    teams = _board_teams(request.user)
    team = _chosen_team(request, teams)
    if team is None:
        return redirect("web:my-requests")

    role = policies.role_in(request.user, team)
    steps = (
        TicketStep.objects.filter(team=team, state=State.ACTIVE)
        .select_related("ticket__creator_team", "ticket__template_version__template", "claimed_by")
        .order_by("activated_at")
    )
    if role == Role.MEMBER and not request.user.is_superuser:
        # members see confidential tickets only when they were given one
        steps = steps.exclude(Q(ticket__is_confidential=True) & ~Q(claimed_by=request.user))

    went_through_team = TicketStep.objects.filter(team=team).values("ticket")
    recent = timezone.now() - timezone.timedelta(days=RECENT_DAYS)
    finished_here = (
        visible_tickets(request.user)
        .filter(pk__in=went_through_team)
        .select_related("creator_team", "template_version__template")
        .order_by("-updated_at")
    )

    columns = [
        {
            "key": "to_take",
            "title": _("To take"),
            "cards": [_step_card(request.user, s) for s in steps if s.claimed_by_id is None],
        },
        {
            "key": "in_progress",
            "title": _("In progress"),
            "cards": [_step_card(request.user, s) for s in steps if s.claimed_by_id is not None],
        },
        {
            "key": "waiting",
            "title": _("Waiting on requester"),
            "cards": [
                _ticket_card(t)
                for t in finished_here.filter(status=TicketStatus.WAITING_ON_REQUESTER)[:30]
            ],
        },
        {
            "key": "resolved",
            "title": _("Resolved this week"),
            "cards": [
                _ticket_card(t)
                for t in finished_here.filter(
                    status__in=[TicketStatus.RESOLVED, TicketStatus.CLOSED], updated_at__gte=recent
                )[:30]
            ],
        },
    ]
    return render(
        request,
        "web/board.html",
        {"team": team, "teams": teams, "columns": columns, "section": "board", "role": role},
    )


def _board_teams(user):
    if user.is_superuser:
        return Team.objects.filter(is_active=True).order_by("kind", "name")
    return Team.objects.filter(is_active=True, memberships__user=user).order_by("kind", "name")


def _chosen_team(request, teams):
    code = request.GET.get("team") or request.session.get("board_team")
    team = teams.filter(code=code).first() if code else None
    team = team or teams.filter(kind=Team.Kind.DEPARTMENT).first() or teams.first()
    if team:
        request.session["board_team"] = team.code
    return team


def _step_card(user, step) -> dict:
    ticket = step.ticket
    return {
        "ticket": ticket,
        "step": step,
        "sent_by": _sender(ticket),
        "since": step.activated_at,
        "who": step.claimed_by,
        "can_claim": step.claimed_by_id is None and policies.can_claim(user, step),
    }


def _ticket_card(ticket) -> dict:
    return {"ticket": ticket, "sent_by": _sender(ticket), "since": ticket.updated_at}


def _sender(ticket) -> str:
    return ticket.creator_team.name if ticket.creator_team else str(ticket.creator)


# --- List -------------------------------------------------------------------


@login_required
def ticket_list(request):
    tickets = (
        visible_tickets(request.user)
        .select_related("creator", "creator_team", "store", "template_version__template")
        .prefetch_related("steps__team", "steps__user", "steps__claimed_by")
    )
    filtered = TicketFilter(request.GET, queryset=tickets, request=request)
    sort = request.GET.get("sort", "updated")
    page = Paginator(filtered.qs.order_by(SORTS.get(sort, "-updated_at")), 25).get_page(
        request.GET.get("page")
    )
    query = request.GET.copy()
    query.pop("page", None)
    return render(
        request,
        "web/list.html",
        {
            "page": page,
            "handled": handled_ids(request.user, page.object_list),
            "sort": sort,
            "query": query.urlencode(),
            "filters": request.GET,
            "statuses": TicketStatus.choices,
            "templates": WorkflowTemplate.objects.filter(is_active=True),
            "stores": Team.objects.filter(kind=Team.Kind.STORE, is_active=True),
            "section": "list",
        },
    )


@login_required
def my_requests(request):
    tickets = (
        Ticket.objects.filter(creator=request.user)
        .select_related("template_version__template", "store")
        .prefetch_related("steps__team", "steps__user")
        .order_by("-updated_at")
    )
    page = Paginator(tickets, 20).get_page(request.GET.get("page"))
    return render(request, "web/my_requests.html", {"page": page, "section": "mine"})


# --- One ticket -------------------------------------------------------------


@login_required
def ticket_detail(request, public_id):
    ticket = get_object_or_404(
        visible_tickets(request.user).select_related(
            "creator", "creator_team", "store", "template_version__template"
        ),
        public_id=public_id,
    )
    handler = is_handler(request.user, ticket)
    steps = list(ticket.steps.select_related("team", "user", "claimed_by", "completed_by"))
    return render(
        request,
        "web/detail.html",
        {
            "ticket": ticket,
            "handler": handler,
            "route": _route(ticket, steps),
            "step_actions": [
                _actions_for(request.user, s) for s in steps if s.state == State.ACTIVE
            ]
            if handler
            else [],
            "creator_actions": _creator_actions(request.user, ticket),
            "activity": activity_for(ticket, request.user, tracking=not handler),
            "last_team_comment": ticket.comments.filter(is_internal=False)
            .exclude(author=ticket.creator)
            .order_by("-created_at")
            .first(),
            "forward_teams": Team.objects.filter(is_active=True).order_by("kind", "name"),
            "forward_departments": Team.objects.filter(
                is_active=True, kind=Team.Kind.DEPARTMENT
            ).order_by("name"),
            "request_files": ticket.attachments.filter(comment__isnull=True),
            "all_files": ticket.attachments.all()
            if handler
            else ticket.attachments.filter(is_internal=False),
            "accept": ACCEPT,
            "section": "list",
        },
    )


def _route(ticket, steps) -> list[dict]:
    """Steps grouped by position, for the route line at the top of the ticket."""
    positions = {}
    for step in steps:
        positions.setdefault(step.position, []).append(step)
    route = []
    for position, group in sorted(positions.items()):
        if all(s.is_finished for s in group):
            state = "done"
        elif any(s.state == State.ACTIVE for s in group):
            state = "current"
        else:
            state = "pending"
        route.append({"position": position, "steps": group, "state": state})
    return route


def _actions_for(user, step) -> dict:
    can_manage = policies.can_manage_step(user, step)
    actions = {
        "step": step,
        "claim": step.claimed_by_id is None and policies.can_claim(user, step),
        "unclaim": step.claimed_by_id is not None
        and not step.user_id
        and (step.claimed_by_id == user.pk or can_manage),
        "work": policies.can_work_on(user, step),
        "skip": step.skippable and can_manage,
        "assign": can_manage and step.team_id is not None,
        "assignees": [],
    }
    if actions["assign"]:
        actions["assignees"] = User.objects.filter(
            memberships__team=step.team,
            memberships__role__in=[Role.MANAGER, Role.MEMBER],
            is_active=True,
        ).order_by("first_name", "username")
    return actions


def _creator_actions(user, ticket) -> dict:
    if not policies.can_act_as_creator(user, ticket):
        return {}
    return {
        "resubmit": ticket.status == TicketStatus.WAITING_ON_REQUESTER,
        "confirm": ticket.status == TicketStatus.RESOLVED,
        "reopen": ticket.status == TicketStatus.RESOLVED,
        "cancel": not ticket.is_finished,
    }


# --- Actions (POST, then back to the ticket) --------------------------------

DONE_MESSAGES = {
    "claim": gettext_noop("You took the ticket."),
    "unclaim": gettext_noop("You released the ticket."),
    "assign": gettext_noop("Ticket assigned."),
    "complete": gettext_noop("Step finished."),
    "send_back": gettext_noop("Ticket sent back."),
    "skip": gettext_noop("Step skipped."),
    "resubmit": gettext_noop("Ticket sent again."),
    "confirm": gettext_noop("Ticket closed. Thank you."),
    "reopen": gettext_noop("Ticket reopened."),
    "cancel": gettext_noop("Ticket cancelled."),
    "comment": gettext_noop("Comment added."),
}


@login_required
@require_POST
def ticket_action(request, public_id, action):
    if action not in DONE_MESSAGES:
        raise Http404
    ticket = get_object_or_404(visible_tickets(request.user), public_id=public_id)
    post, user = request.POST, request.user
    step_id = post.get("step")
    version = post.get("version") or None

    try:
        if action == "claim":
            services.claim_step(user, ticket, step_id, version)
        elif action == "unclaim":
            services.unclaim_step(user, ticket, step_id, version)
        elif action == "assign":
            assignee = User.objects.filter(username=post.get("assignee"), is_active=True).first()
            if assignee is None:
                raise TicketError(_("Choose who to assign."))  # noqa: TRY301
            services.assign_step(user, ticket, step_id, assignee, version)
        elif action == "complete":
            step = get_object_or_404(TicketStep, pk=step_id, ticket=ticket)
            forward = read_targets(post.getlist("forward_to"))
            services.complete_step(
                user,
                ticket,
                step_id,
                data=read_step_data(step.fields, post),
                comment=post.get("comment", ""),
                forward_to=forward,
                expected_version=version,
            )
        elif action == "send_back":
            services.send_back(user, ticket, step_id, post.get("reason", ""), version)
        elif action == "skip":
            services.skip_step(user, ticket, step_id, post.get("reason", ""), version)
        elif action == "resubmit":
            services.resubmit(user, ticket, post.get("comment", ""), version)
        elif action == "confirm":
            services.confirm_resolution(user, ticket, version)
        elif action == "reopen":
            services.reopen(user, ticket, post.get("reason", ""), version)
        elif action == "cancel":
            services.cancel(user, ticket, post.get("reason", ""), version)
        elif action == "comment":
            services.add_comment(
                user,
                ticket,
                post.get("body", ""),
                post.get("internal") == "1",
                files=request.FILES.getlist("files"),
            )
    except TicketError as error:
        messages.error(request, _error_text(error))
    else:
        messages.success(request, _(DONE_MESSAGES[action]))

    next_url = post.get("next")
    if next_url and next_url.startswith("/") and not next_url.startswith("//"):
        return redirect(next_url)
    return redirect("web:ticket", public_id=public_id)


def _error_text(error: TicketError) -> str:
    fields = {k: v for k, v in error.details.items() if k != "current_version"}
    if not fields:
        return error.message
    problems = "; ".join(f"{field}: {_flat(problem)}" for field, problem in fields.items())
    return f"{error.message} ({problems})"


def _flat(problem) -> str:
    return " ".join(problem) if isinstance(problem, list | tuple) else str(problem)


# --- New ticket -------------------------------------------------------------


@login_required
def new_ticket(request):
    templates = WorkflowTemplate.objects.filter(is_active=True).order_by("name")
    creator_teams = [
        m.team
        for m in Membership.objects.filter(user=request.user).select_related("team")
        if policies.can_create_from(request.user, m.team)
    ]
    chosen = {"type": request.GET.get("type", "general")}

    if request.method == "POST":
        post = request.POST
        chosen = post
        kind = post.get("type", "general")
        try:
            ticket = services.create_ticket(
                actor=request.user,
                title=post.get("title", ""),
                description=post.get("description", ""),
                template_key=None if kind == "general" else kind,
                targets=read_targets(post.getlist("targets")) if kind == "general" else None,
                parallel=post.get("parallel") == "1",
                creator_team=Team.objects.filter(code=post.get("creator_team")).first(),
                store=Team.objects.filter(code=post.get("store"), kind=Team.Kind.STORE).first(),
                files=request.FILES.getlist("files"),
            )
        except TicketError as error:
            messages.error(request, _error_text(error))
        else:
            messages.success(request, _("Ticket %(id)s sent.") % {"id": ticket.public_id})
            return redirect("web:ticket", public_id=ticket.public_id)

    return render(
        request,
        "web/new.html",
        {
            "templates": [(t, t.current_version()) for t in templates if t.current_version()],
            "departments": Team.objects.filter(kind=Team.Kind.DEPARTMENT, is_active=True),
            "stores": Team.objects.filter(kind=Team.Kind.STORE, is_active=True),
            "people": User.objects.filter(is_active=True, memberships__isnull=False)
            .exclude(pk=request.user.pk)
            .exclude(memberships__role=Role.VIEWER)
            .distinct()
            .order_by("first_name", "username"),
            "creator_teams": creator_teams,
            # a store manager sends only to departments: no stores or people to choose from
            "sends_as_store": bool(creator_teams)
            and all(team.is_store for team in creator_teams)
            and not request.user.is_superuser,
            "accept": ACCEPT,
            "chosen": chosen,
            "chosen_targets": chosen.getlist("targets") if hasattr(chosen, "getlist") else [],
            "can_create": bool(creator_teams) or request.user.is_superuser,
            "section": "new",
        },
    )


# --- Files ------------------------------------------------------------------


@login_required
def download(request, pk):
    """A ticket file, after checking that this person may see it. ?inline=1 shows pictures."""
    attachment = attachment_for(request.user, pk)
    return file_response(attachment, inline=request.GET.get("inline") == "1")


# --- Notifications and search -----------------------------------------------


@login_required
def notifications(request):
    if request.method == "POST":
        request.user.notifications.filter(is_read=False).update(is_read=True)
        return redirect("web:notifications")
    items = request.user.notifications.select_related(
        "event__ticket", "event__step__team", "event__step__user"
    )[:50]
    return render(
        request,
        "web/notifications.html",
        {
            "items": [{"n": n, "text": describe(n.event)} for n in items],
            "section": "notifications",
        },
    )


@login_required
def search(request):
    """The top bar's search: a ticket number opens it, anything else lists matches."""
    text = request.GET.get("q", "").strip()
    match = visible_tickets(request.user).filter(public_id__iexact=text).first()
    if match:
        return redirect("web:ticket", public_id=match.public_id)
    return redirect(f"{reverse('web:list')}?search={text}")


def unread_count(request) -> dict:
    """Context processor: the bell's number and the teams for the side menu."""
    if not request.user.is_authenticated:
        return {}
    return {
        "unread_count": request.user.notifications.filter(is_read=False).count(),
        "max_upload_mb": settings.MAX_UPLOAD_MB,
    }
