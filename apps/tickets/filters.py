"""
Filters for GET /api/v1/tickets/

  ?status=open&status=in_progress   one or more statuses
  ?priority=urgent                  low, normal or urgent
  ?type=onboarding                  template key, or "general"
  ?store=011                        store code (Cegid)
  ?waiting_in=IT                    a step is active in this team now
  ?created_by_me=true / ?assigned_to_me=true
  ?created_after=2026-12-01&created_before=2026-12-31
  ?search=printer                   title or ticket id
"""

import django_filters
from django.db.models import Q

from .models import Priority, Ticket, TicketStatus, TicketStep


class TicketFilter(django_filters.FilterSet):
    status = django_filters.MultipleChoiceFilter(choices=TicketStatus.choices)
    priority = django_filters.MultipleChoiceFilter(choices=Priority.choices)
    type = django_filters.CharFilter(method="filter_type")
    store = django_filters.CharFilter(field_name="store__code")
    creator_team = django_filters.CharFilter(field_name="creator_team__code")
    waiting_in = django_filters.CharFilter(method="filter_waiting_in")
    created_by_me = django_filters.BooleanFilter(method="filter_created_by_me")
    assigned_to_me = django_filters.BooleanFilter(method="filter_assigned_to_me")
    created_after = django_filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    created_before = django_filters.DateFilter(field_name="created_at", lookup_expr="date__lte")
    search = django_filters.CharFilter(method="filter_search")

    class Meta:
        model = Ticket
        fields = []

    def filter_type(self, queryset, name, value):
        if value == "general":
            return queryset.filter(template_version__isnull=True)
        return queryset.filter(template_version__template__key=value)

    def filter_waiting_in(self, queryset, name, value):
        active = TicketStep.objects.filter(team__code=value, state=TicketStep.State.ACTIVE)
        return queryset.filter(pk__in=active.values("ticket"))

    def filter_created_by_me(self, queryset, name, value):
        user = self.request.user
        return queryset.filter(creator=user) if value else queryset.exclude(creator=user)

    def filter_assigned_to_me(self, queryset, name, value):
        mine = TicketStep.objects.filter(
            claimed_by=self.request.user, state=TicketStep.State.ACTIVE
        ).values("ticket")
        return queryset.filter(pk__in=mine) if value else queryset.exclude(pk__in=mine)

    def filter_search(self, queryset, name, value):
        return queryset.filter(Q(title__icontains=value) | Q(public_id__iexact=value))
