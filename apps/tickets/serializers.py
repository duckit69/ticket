"""
JSON shapes of the API.

Two views of a ticket:
  - TicketSerializer          for people working on it (names, form data, all steps)
  - TicketTrackingSerializer  for the creator: status and *where* it is, never *who*
The list endpoint uses TicketListSerializer, which is safe for both.
"""

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.accounts.models import Team, User
from apps.workflows.models import WorkflowTemplate

from .models import Attachment, Comment, Priority, Ticket, TicketEvent, TicketStep
from .services import Target

# --- Small pieces -----------------------------------------------------------


class TeamSerializer(serializers.ModelSerializer):
    class Meta:
        model = Team
        fields = ["code", "name", "kind"]


class UserRefSerializer(serializers.ModelSerializer):
    full_name = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["username", "full_name"]

    def get_full_name(self, user) -> str:
        return user.get_full_name() or user.username


class TargetSerializer(serializers.Serializer):
    """{"team": "IT"} or {"user": "a.benali"}"""

    team = serializers.SlugRelatedField(
        slug_field="code", queryset=Team.objects.filter(is_active=True), required=False
    )
    user = serializers.SlugRelatedField(
        slug_field="username", queryset=User.objects.filter(is_active=True), required=False
    )

    def validate(self, attrs):
        if bool(attrs.get("team")) == bool(attrs.get("user")):
            raise serializers.ValidationError("Give either a team or a user.")
        return attrs


def to_targets(items) -> list[Target]:
    return [Target(team=item.get("team"), user=item.get("user")) for item in items or []]


def _where(ticket: Ticket) -> list[str]:
    """Names of the queues holding the ticket now (teams, or the person it was sent to)."""
    return [
        step.queue_label for step in ticket.steps.all() if step.state == TicketStep.State.ACTIVE
    ]


def _ticket_type(ticket: Ticket) -> str:
    return ticket.template_version.template.key if ticket.template_version else "general"


# --- Steps ------------------------------------------------------------------


class StepSerializer(serializers.ModelSerializer):
    team = serializers.SlugRelatedField(slug_field="code", read_only=True)
    user = UserRefSerializer(read_only=True)
    claimed_by = UserRefSerializer(read_only=True)
    completed_by = UserRefSerializer(read_only=True)
    queue = serializers.CharField(source="queue_label", read_only=True)

    class Meta:
        model = TicketStep
        fields = [
            "id",
            "position",
            "name",
            "queue",
            "team",
            "user",
            "state",
            "activated_at",
            "claimed_by",
            "claimed_at",
            "completed_by",
            "completed_at",
            "fields",
            "data",
            "skippable",
        ]


class StepTrackingSerializer(serializers.ModelSerializer):
    queue = serializers.CharField(source="queue_label", read_only=True)

    class Meta:
        model = TicketStep
        fields = ["position", "name", "queue", "state", "activated_at", "completed_at"]


# --- Tickets ----------------------------------------------------------------


class _TicketBase(serializers.ModelSerializer):
    type = serializers.SerializerMethodField()
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    where = serializers.SerializerMethodField()
    creator = UserRefSerializer(read_only=True)
    creator_team = serializers.SlugRelatedField(slug_field="code", read_only=True)
    store = serializers.SlugRelatedField(slug_field="code", read_only=True)
    requested_by = serializers.CharField(source="requested_by_name", read_only=True)

    def get_type(self, ticket) -> str:
        return _ticket_type(ticket)

    def get_where(self, ticket) -> list[str]:
        return _where(ticket)


class TicketListSerializer(_TicketBase):
    class Meta:
        model = Ticket
        fields = [
            "public_id",
            "title",
            "type",
            "status",
            "status_label",
            "priority",
            "where",
            "creator",
            "creator_team",
            "store",
            "is_confidential",
            "version",
            "created_at",
            "updated_at",
        ]


class TicketTrackingSerializer(_TicketBase):
    steps = StepTrackingSerializer(many=True, read_only=True)
    view = serializers.SerializerMethodField()

    class Meta:
        model = Ticket
        fields = [
            "public_id",
            "title",
            "description",
            "requested_by",
            "request_data",
            "type",
            "status",
            "status_label",
            "priority",
            "where",
            "steps",
            "creator",
            "creator_team",
            "store",
            "version",
            "created_at",
            "updated_at",
            "resolved_at",
            "closed_at",
            "view",
        ]

    def get_view(self, ticket) -> str:
        return "tracking"


class TicketSerializer(_TicketBase):
    steps = StepSerializer(many=True, read_only=True)
    template_version = serializers.IntegerField(source="template_version.number", default=None)
    view = serializers.SerializerMethodField()

    class Meta:
        model = Ticket
        fields = [
            "public_id",
            "title",
            "description",
            "requested_by",
            "request_data",
            "type",
            "template_version",
            "is_confidential",
            "status",
            "status_label",
            "priority",
            "current_position",
            "where",
            "steps",
            "creator",
            "creator_team",
            "store",
            "version",
            "created_at",
            "updated_at",
            "resolved_at",
            "closed_at",
            "view",
        ]

    def get_view(self, ticket) -> str:
        return "full"


# --- Input ------------------------------------------------------------------


class TicketCreateSerializer(serializers.Serializer):
    title = serializers.CharField(
        max_length=200,
        required=False,
        allow_blank=True,
        default="",
        help_text="Required for a general ticket; a process is named after its template.",
    )
    description = serializers.CharField(required=False, allow_blank=True, default="")
    template = serializers.SlugRelatedField(
        slug_field="key",
        queryset=WorkflowTemplate.objects.filter(is_active=True),
        required=False,
        help_text="Template key; leave empty for a general ticket.",
    )
    targets = TargetSerializer(many=True, required=False)
    parallel = serializers.BooleanField(
        default=False, help_text="General tickets: send to all targets at once."
    )
    creator_team = serializers.SlugRelatedField(
        slug_field="code", queryset=Team.objects.filter(is_active=True), required=False
    )
    store = serializers.SlugRelatedField(
        slug_field="code",
        queryset=Team.objects.filter(is_active=True, kind=Team.Kind.STORE),
        required=False,
    )

    requested_by = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
        default="",
        help_text="Who in the store asks (first and last name); required from a store.",
    )
    request_data = serializers.JSONField(
        required=False,
        default=dict,
        help_text="Answers to the template's request form (see /ticket-types/).",
    )
    priority = serializers.ChoiceField(choices=Priority.choices, default=Priority.NORMAL)

    def validate(self, attrs):
        if attrs.get("template") and attrs.get("targets"):
            raise serializers.ValidationError("Use a template or targets, not both.")
        if not attrs.get("template") and not attrs.get("targets"):
            raise serializers.ValidationError("Choose a template or at least one target.")
        return attrs


class TicketUpdateSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=200, required=False)
    description = serializers.CharField(required=False, allow_blank=True)


class PrioritySerializer(serializers.Serializer):
    priority = serializers.ChoiceField(choices=Priority.choices)


class CompleteStepSerializer(serializers.Serializer):
    data = serializers.DictField(required=False, default=dict)
    comment = serializers.CharField(required=False, allow_blank=True, default="")
    forward_to = TargetSerializer(many=True, required=False, default=list)


class ReasonSerializer(serializers.Serializer):
    reason = serializers.CharField()


class OptionalCommentSerializer(serializers.Serializer):
    comment = serializers.CharField(required=False, allow_blank=True, default="")


class OptionalReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, default="")


class AssignSerializer(serializers.Serializer):
    assignee = serializers.SlugRelatedField(
        slug_field="username", queryset=User.objects.filter(is_active=True)
    )


class CommentCreateSerializer(serializers.Serializer):
    """JSON, or multipart/form-data with one or more `files` (body may then be empty)."""

    body = serializers.CharField(required=False, allow_blank=True, default="")
    internal = serializers.BooleanField(default=False)
    files = serializers.ListField(child=serializers.FileField(), required=False, default=list)


# --- Comments and history ---------------------------------------------------


class AttachmentSerializer(serializers.ModelSerializer):
    download = serializers.SerializerMethodField()

    class Meta:
        model = Attachment
        fields = [
            "id",
            "name",
            "content_type",
            "size",
            "is_internal",
            "comment",
            "created_at",
            "download",
        ]

    def get_download(self, attachment) -> str:
        """Path of the protected download (same login as the API)."""
        return f"/api/v1/tickets/{attachment.ticket.public_id}/attachments/{attachment.pk}/"


class CommentSerializer(serializers.ModelSerializer):
    author = serializers.SerializerMethodField()
    is_mine = serializers.SerializerMethodField()
    attachments = AttachmentSerializer(many=True, read_only=True)

    class Meta:
        model = Comment
        fields = ["id", "author", "is_mine", "body", "is_internal", "attachments", "created_at"]

    @extend_schema_field(UserRefSerializer(allow_null=True))
    def get_author(self, comment):
        if self.context.get("tracking") and comment.author_id != self._user().pk:
            return None  # the creator sees where the ticket is, not who handles it
        return UserRefSerializer(comment.author).data

    def get_is_mine(self, comment) -> bool:
        return comment.author_id == self._user().pk

    def _user(self):
        return self.context["request"].user


class EventSerializer(serializers.ModelSerializer):
    """Full event, for people working on the ticket and for the integration feed."""

    ticket = serializers.CharField(source="ticket.public_id")
    actor = serializers.SlugRelatedField(slug_field="username", read_only=True)
    step = serializers.SerializerMethodField()

    class Meta:
        model = TicketEvent
        fields = [
            "id",
            "ticket",
            "type",
            "actor",
            "step",
            "status_after",
            "is_internal",
            "payload",
            "created_at",
        ]

    @extend_schema_field(serializers.DictField(allow_null=True))
    def get_step(self, event):
        if event.step is None:
            return None
        return {"id": event.step_id, "name": event.step.name, "queue": event.step.queue_label}


class TrackingEventSerializer(serializers.ModelSerializer):
    """History for the creator: what happened and where, without people's names."""

    by_you = serializers.SerializerMethodField()
    queue = serializers.SerializerMethodField()

    class Meta:
        model = TicketEvent
        fields = ["id", "type", "queue", "status_after", "by_you", "created_at"]

    def get_by_you(self, event) -> bool:
        return event.actor_id == self.context["request"].user.pk

    def get_queue(self, event):
        return event.step.queue_label if event.step else None
