"""
REST API v1. Views are thin: read the input, call a function in services.py,
return the ticket. All rules live in services.py and policies.py.

Concurrency: every ticket answer carries `ETag: "<version>"`. Send it back as
`If-Match` on changes; if someone changed the ticket meanwhile you get 412.
"""

from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import ApiClient, Membership, Team
from apps.workflows.models import WorkflowTemplate

from . import services
from .downloads import attachment_for, file_response
from .errors import InvalidData
from .filters import TicketFilter
from .idempotency import run_idempotent
from .models import PRIORITY_ORDER, Ticket, TicketEvent, TicketStep
from .policies import can_view_board
from .queries import is_handler, my_queue, visible_tickets
from .serializers import (
    AssignSerializer,
    AttachmentSerializer,
    CommentCreateSerializer,
    CommentSerializer,
    CompleteStepSerializer,
    EventSerializer,
    OptionalCommentSerializer,
    OptionalReasonSerializer,
    PrioritySerializer,
    ReasonSerializer,
    TeamSerializer,
    TicketCreateSerializer,
    TicketListSerializer,
    TicketSerializer,
    TicketTrackingSerializer,
    TicketUpdateSerializer,
    TrackingEventSerializer,
    UserRefSerializer,
    to_targets,
)

STEP = r"steps/(?P<step_id>\d+)"
IF_MATCH = OpenApiParameter(
    "If-Match",
    str,
    OpenApiParameter.HEADER,
    required=False,
    description="The ticket version you loaded (from ETag). 412 if it changed meanwhile.",
)


def expected_version(request) -> int | None:
    raw = request.headers.get("If-Match")
    if not raw:
        return None
    try:
        return int(raw.removeprefix("W/").strip('"'))
    except ValueError:
        raise InvalidData('If-Match must be the ticket version, e.g. "3".') from None


def _validated(serializer_class, request):
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


class TicketViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    lookup_field = "public_id"
    filterset_class = TicketFilter
    serializer_class = TicketListSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):  # building the API docs
            return Ticket.objects.none()
        steps = Prefetch("steps", queryset=TicketStep.objects.select_related("team", "user"))
        return (
            visible_tickets(self.request.user)
            .select_related("creator", "creator_team", "store", "template_version__template")
            .prefetch_related(steps)
            .order_by("-created_at")
        )

    def ticket_response(self, ticket: Ticket, http_status=status.HTTP_200_OK) -> Response:
        """Answer with the right view of the ticket and its version as ETag."""
        steps = TicketStep.objects.select_related("team", "user", "claimed_by", "completed_by")
        ticket = (
            Ticket.objects.select_related(
                "creator", "creator_team", "store", "template_version__template"
            )
            .prefetch_related(Prefetch("steps", queryset=steps))
            .get(pk=ticket.pk)
        )
        serializer_class = (
            TicketSerializer if is_handler(self.request.user, ticket) else TicketTrackingSerializer
        )
        response = Response(serializer_class(ticket).data, status=http_status)
        response["ETag"] = f'"{ticket.version}"'
        return response

    # --- Read ---------------------------------------------------------------

    @extend_schema(responses=TicketSerializer)
    def retrieve(self, request, *args, **kwargs):
        return self.ticket_response(self.get_object())

    # --- Create and edit ----------------------------------------------------

    @extend_schema(
        request=TicketCreateSerializer,
        responses={201: TicketSerializer},
        parameters=[OpenApiParameter("Idempotency-Key", str, OpenApiParameter.HEADER)],
    )
    def create(self, request, *args, **kwargs):
        def do_create():
            data = _validated(TicketCreateSerializer, request)
            template = data.get("template")
            ticket = services.create_ticket(
                actor=request.user,
                title=data["title"],
                description=data["description"],
                template_key=template.key if template else None,
                targets=to_targets(data.get("targets")),
                parallel=data["parallel"],
                creator_team=data.get("creator_team"),
                store=data.get("store"),
                request_data=data.get("request_data") or None,
                requested_by=data.get("requested_by", ""),
                priority=data["priority"],
            )
            return self.ticket_response(ticket, status.HTTP_201_CREATED)

        return run_idempotent(request, do_create)

    @extend_schema(
        request=TicketUpdateSerializer, responses=TicketSerializer, parameters=[IF_MATCH]
    )
    def partial_update(self, request, *args, **kwargs):
        data = _validated(TicketUpdateSerializer, request)
        ticket = services.update_ticket(
            request.user, self.get_object(), data, expected_version(request)
        )
        return self.ticket_response(ticket)

    # --- Step actions -------------------------------------------------------

    @extend_schema(request=None, responses=TicketSerializer, parameters=[IF_MATCH])
    @action(detail=True, methods=["post"], url_path=f"{STEP}/claim")
    def claim(self, request, step_id, **kwargs):
        ticket = services.claim_step(
            request.user, self.get_object(), step_id, expected_version(request)
        )
        return self.ticket_response(ticket)

    @extend_schema(request=None, responses=TicketSerializer, parameters=[IF_MATCH])
    @action(detail=True, methods=["post"], url_path=f"{STEP}/unclaim")
    def unclaim(self, request, step_id, **kwargs):
        ticket = services.unclaim_step(
            request.user, self.get_object(), step_id, expected_version(request)
        )
        return self.ticket_response(ticket)

    @extend_schema(request=AssignSerializer, responses=TicketSerializer, parameters=[IF_MATCH])
    @action(detail=True, methods=["post"], url_path=f"{STEP}/assign")
    def assign(self, request, step_id, **kwargs):
        data = _validated(AssignSerializer, request)
        ticket = services.assign_step(
            request.user, self.get_object(), step_id, data["assignee"], expected_version(request)
        )
        return self.ticket_response(ticket)

    @extend_schema(
        request=CompleteStepSerializer, responses=TicketSerializer, parameters=[IF_MATCH]
    )
    @action(detail=True, methods=["post"], url_path=f"{STEP}/complete")
    def complete(self, request, step_id, **kwargs):
        data = _validated(CompleteStepSerializer, request)
        ticket = services.complete_step(
            request.user,
            self.get_object(),
            step_id,
            data=data["data"],
            comment=data["comment"],
            forward_to=to_targets(data["forward_to"]),
            expected_version=expected_version(request),
        )
        return self.ticket_response(ticket)

    @extend_schema(request=ReasonSerializer, responses=TicketSerializer, parameters=[IF_MATCH])
    @action(detail=True, methods=["post"], url_path=f"{STEP}/send-back")
    def send_back(self, request, step_id, **kwargs):
        data = _validated(ReasonSerializer, request)
        ticket = services.send_back(
            request.user, self.get_object(), step_id, data["reason"], expected_version(request)
        )
        return self.ticket_response(ticket)

    @extend_schema(request=ReasonSerializer, responses=TicketSerializer, parameters=[IF_MATCH])
    @action(detail=True, methods=["post"], url_path=f"{STEP}/skip")
    def skip(self, request, step_id, **kwargs):
        data = _validated(ReasonSerializer, request)
        ticket = services.skip_step(
            request.user, self.get_object(), step_id, data["reason"], expected_version(request)
        )
        return self.ticket_response(ticket)

    # --- Creator actions ----------------------------------------------------

    @extend_schema(
        request=OptionalCommentSerializer, responses=TicketSerializer, parameters=[IF_MATCH]
    )
    @action(detail=True, methods=["post"])
    def resubmit(self, request, **kwargs):
        data = _validated(OptionalCommentSerializer, request)
        ticket = services.resubmit(
            request.user, self.get_object(), data["comment"], expected_version(request)
        )
        return self.ticket_response(ticket)

    @extend_schema(request=None, responses=TicketSerializer, parameters=[IF_MATCH])
    @action(detail=True, methods=["post"])
    def confirm(self, request, **kwargs):
        ticket = services.confirm_resolution(
            request.user, self.get_object(), expected_version(request)
        )
        return self.ticket_response(ticket)

    @extend_schema(request=ReasonSerializer, responses=TicketSerializer, parameters=[IF_MATCH])
    @action(detail=True, methods=["post"])
    def reopen(self, request, **kwargs):
        data = _validated(ReasonSerializer, request)
        ticket = services.reopen(
            request.user, self.get_object(), data["reason"], expected_version(request)
        )
        return self.ticket_response(ticket)

    @extend_schema(
        request=OptionalReasonSerializer, responses=TicketSerializer, parameters=[IF_MATCH]
    )
    @action(detail=True, methods=["post"])
    def cancel(self, request, **kwargs):
        data = _validated(OptionalReasonSerializer, request)
        ticket = services.cancel(
            request.user, self.get_object(), data["reason"], expected_version(request)
        )
        return self.ticket_response(ticket)

    @extend_schema(request=PrioritySerializer, responses=TicketSerializer, parameters=[IF_MATCH])
    @action(detail=True, methods=["post"])
    def priority(self, request, **kwargs):
        data = _validated(PrioritySerializer, request)
        ticket = services.set_priority(
            request.user, self.get_object(), data["priority"], expected_version(request)
        )
        return self.ticket_response(ticket)

    # --- Comments and history -----------------------------------------------

    @extend_schema(
        methods=["post"], request=CommentCreateSerializer, responses={201: CommentSerializer}
    )
    @extend_schema(methods=["get"], responses=CommentSerializer(many=True))
    @action(detail=True, methods=["get", "post"])
    def comments(self, request, **kwargs):
        ticket = self.get_object()
        handler = is_handler(request.user, ticket)
        context = {"request": request, "tracking": not handler}

        if request.method == "POST":
            data = _validated(CommentCreateSerializer, request)
            comment = services.add_comment(
                request.user, ticket, data["body"], data["internal"], files=data["files"]
            )
            return Response(CommentSerializer(comment, context=context).data, status=201)

        comments = ticket.comments.select_related("author").prefetch_related("attachments__ticket")
        if not handler:
            comments = comments.filter(is_internal=False)
        return Response(CommentSerializer(comments, many=True, context=context).data)

    @extend_schema(responses=AttachmentSerializer(many=True))
    @action(detail=True, methods=["get"])
    def attachments(self, request, **kwargs):
        """Every file of the ticket you may see (send files with POST .../comments/)."""
        ticket = self.get_object()
        files = ticket.attachments.select_related("ticket")
        if not is_handler(request.user, ticket):
            files = files.filter(is_internal=False)
        return Response(AttachmentSerializer(files, many=True).data)

    @extend_schema(responses={(200, "application/octet-stream"): bytes})
    @action(detail=True, methods=["get"], url_path=r"attachments/(?P<attachment_id>\d+)")
    def download(self, request, attachment_id, **kwargs):
        ticket = self.get_object()
        attachment = attachment_for(request.user, attachment_id)
        if attachment.ticket_id != ticket.pk:
            raise Http404
        return file_response(attachment, inline=request.query_params.get("inline") == "1")

    @extend_schema(responses=EventSerializer(many=True))
    @action(detail=True, methods=["get"])
    def history(self, request, **kwargs):
        ticket = self.get_object()
        events = ticket.events.select_related("actor", "step__team", "step__user", "ticket")
        if is_handler(request.user, ticket):
            return Response(EventSerializer(events, many=True).data)
        events = events.filter(is_internal=False)
        serializer = TrackingEventSerializer(events, many=True, context={"request": request})
        return Response(serializer.data)


class MyQueueView(APIView):
    """Steps I can pick up or am working on, oldest ticket first."""

    @extend_schema(responses=None)
    def get(self, request, version):
        steps = my_queue(request.user)[:200]
        return Response(
            [
                {
                    "ticket": step.ticket.public_id,
                    "title": step.ticket.title,
                    "step_id": step.pk,
                    "step": step.name,
                    "team": step.team.code if step.team else None,
                    "claimed_by": UserRefSerializer(step.claimed_by).data
                    if step.claimed_by
                    else None,
                    "is_mine": step.claimed_by_id == request.user.pk,
                    "activated_at": step.activated_at,
                }
                for step in steps
            ]
        )


class EventFeedView(APIView):
    """
    Integration feed: every event of the tickets this account can see, oldest first.
    Poll with ?after=<last id you processed>&limit=100 and keep `next_after`.
    API keys need the events:read scope; people must be super admins.
    """

    required_scope = ApiClient.Scope.EVENTS_READ

    @extend_schema(
        parameters=[
            OpenApiParameter("after", int, description="Last event id already processed"),
            OpenApiParameter("limit", int, description="1–500, default 100"),
        ],
        responses=EventSerializer(many=True),
    )
    def get(self, request, version):
        if not isinstance(request.auth, ApiClient) and not request.user.is_superuser:
            raise PermissionDenied("The event feed is for API keys and super admins.")
        try:
            after = int(request.query_params.get("after", 0))
            limit = min(max(int(request.query_params.get("limit", 100)), 1), 500)
        except ValueError:
            raise InvalidData("after and limit must be numbers.") from None

        events = list(
            TicketEvent.objects.filter(
                id__gt=after, ticket__in=visible_tickets(request.user).values("pk")
            )
            .select_related("ticket", "actor", "step__team", "step__user")
            .order_by("id")[:limit]
        )
        return Response(
            {
                "results": EventSerializer(events, many=True).data,
                "next_after": events[-1].id if events else after,
            }
        )


class MeView(APIView):
    @extend_schema(responses=None)
    def get(self, request, version):
        user = request.user
        memberships = Membership.objects.filter(user=user).select_related("team")
        return Response(
            {
                **UserRefSerializer(user).data,
                "is_super_admin": user.is_superuser,
                "language": user.preferred_language,
                "teams": [{**TeamSerializer(m.team).data, "role": m.role} for m in memberships],
                "unread_notifications": user.notifications.filter(is_read=False).count(),
            }
        )


class TeamListView(APIView):
    """Departments and stores, for choosing where to send a ticket."""

    @extend_schema(responses=TeamSerializer(many=True))
    def get(self, request, version):
        teams = Team.objects.filter(is_active=True)
        kind = request.query_params.get("kind")
        if kind:
            teams = teams.filter(kind=kind)
        return Response(TeamSerializer(teams, many=True).data)


class TicketTypeListView(APIView):
    """What can be created: "general" plus every active template with its current steps."""

    @extend_schema(responses=None)
    def get(self, request, version):
        types = [{"key": "general", "name": "General", "needs_store": False, "steps": []}]
        for template in WorkflowTemplate.objects.filter(is_active=True).order_by("name"):
            current = template.current_version()
            if current is None:
                continue
            steps = list(current.steps.select_related("team"))
            types.append(
                {
                    "key": template.key,
                    "name": template.name,
                    "description": template.description,
                    "confidential": template.is_confidential,
                    "started_by": template.started_by,
                    "version": current.number,
                    "request_fields": current.request_fields,
                    "needs_store": any(s.goes_to_ticket_store for s in steps),
                    "steps": [
                        {
                            "position": s.position,
                            "name": s.name,
                            "team": s.team.code if s.team else "ticket store",
                            "fields": s.fields,
                        }
                        for s in steps
                    ],
                }
            )
        return Response(types)


def board_data(team: Team) -> dict:
    """What a department TV shows: steps waiting in the team, oldest first."""
    steps = (
        TicketStep.objects.filter(team=team, state=TicketStep.State.ACTIVE)
        .select_related("ticket__creator_team", "ticket__creator", "claimed_by")
        .order_by("activated_at")
    )
    rows = [
        {
            "ticket": step.ticket.public_id,
            "title": None if step.ticket.is_confidential else step.ticket.title,
            "confidential": step.ticket.is_confidential,
            "step": step.name,
            "sent_by": step.ticket.creator_team.name
            if step.ticket.creator_team
            else str(step.ticket.creator),
            "status": step.ticket.status,
            "priority": step.ticket.priority,
            "claimed_by": step.claimed_by.first_name or step.claimed_by.username
            if step.claimed_by
            else None,
            "waiting_since": step.activated_at,
        }
        for step in steps
    ]
    rows.sort(key=lambda row: PRIORITY_ORDER.get(row["priority"], 1))  # urgent first, then oldest
    return {
        "team": TeamSerializer(team).data,
        "waiting": sum(1 for row in rows if row["claimed_by"] is None),
        "in_progress": sum(1 for row in rows if row["claimed_by"] is not None),
        "steps": rows,
    }


class BoardView(APIView):
    @extend_schema(responses=None)
    def get(self, request, version, code):
        team = get_object_or_404(Team, code=code, is_active=True)
        if not can_view_board(request.user, team):
            raise Http404
        return Response(board_data(team))
