"""
Numbers for the statistics page, for the departments a manager runs.

Everything is computed from tickets and steps (no extra tables), over a period
of days. Durations are in minutes; times are taken as they are, nights and
week-ends included.
"""

from collections import Counter, defaultdict
from datetime import timedelta
from statistics import median

from django.db.models import Q
from django.utils import timezone

from apps.tickets.models import FINISHED_STATUSES, Priority, Ticket, TicketStep

State = TicketStep.State
LATE_AFTER = timedelta(hours=24)


def _minutes(start, end) -> int | None:
    if start is None or end is None:
        return None
    return max(int((end - start).total_seconds() // 60), 0)


def _average(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values)) if values else None


def _median(values):
    values = [v for v in values if v is not None]
    return round(median(values)) if values else None


def _waited(step, now) -> timedelta:
    return now - step.activated_at if step.activated_at else timedelta(0)


def _is_open(ticket) -> bool:
    return ticket.status not in FINISHED_STATUSES and not ticket.resolved_at


def compute(departments, days: int) -> dict:
    now = timezone.now()
    since = now - timedelta(days=days)
    departments = list(departments)
    every_step = TicketStep.objects.filter(team__in=departments)
    # only what the period or the current queues need
    steps = list(
        every_step.filter(
            Q(activated_at__gte=since) | Q(completed_at__gte=since) | Q(state=State.ACTIVE)
        )
    )

    per_department = []
    for team in departments:
        mine = [s for s in steps if s.team_id == team.pk]
        received = [s for s in mine if s.activated_at and s.activated_at >= since]
        finished = [
            s for s in mine if s.state == State.DONE and s.completed_at and s.completed_at >= since
        ]
        active = [s for s in mine if s.state == State.ACTIVE]
        handling = [_minutes(s.activated_at, s.completed_at) for s in finished]
        per_department.append(
            {
                "team": team,
                "received": len(received),
                "finished": len(finished),
                "open": len(active),
                "late": sum(1 for s in active if _waited(s, now) > LATE_AFTER),
                "average": _average(handling),
                "median": _median(handling),
                "to_take": _average(
                    _minutes(s.activated_at, s.claimed_at) for s in received if s.claimed_at
                ),
            }
        )

    tickets = (
        Ticket.objects.filter(pk__in=every_step.values("ticket"), created_at__gte=since)
        .select_related("store", "creator_team", "template_version__template")
        .distinct()
    )
    tickets = list(tickets)

    stores = defaultdict(list)
    for ticket in tickets:
        store = ticket.store or (
            ticket.creator_team if ticket.creator_team and ticket.creator_team.is_store else None
        )
        if store:
            stores[store].append(ticket)
    per_store = sorted(
        (
            {
                "store": store,
                "count": len(items),
                "open": sum(1 for t in items if _is_open(t)),
                "urgent": sum(1 for t in items if t.priority == Priority.URGENT),
                "average": _average(_minutes(t.created_at, t.resolved_at) for t in items),
            }
            for store, items in stores.items()
        ),
        key=lambda row: (-row["count"], row["store"].code),
    )

    types = Counter(
        t.template_version.template.name if t.template_version else None for t in tickets
    )
    by_day = Counter(timezone.localtime(t.created_at).date() for t in tickets)
    first_day = timezone.localtime(since).date()
    days_list = [first_day + timedelta(days=i + 1) for i in range(days)]

    active = every_step.filter(state=State.ACTIVE)
    open_now = Ticket.objects.filter(pk__in=active.values("ticket"))
    return {
        "days": days,
        "totals": {
            "tickets": len(tickets),
            "open": open_now.count(),
            "urgent": open_now.filter(priority=Priority.URGENT).count(),
            "late": active.filter(activated_at__lt=now - LATE_AFTER).count(),
            "resolved": sum(1 for t in tickets if t.resolved_at),
            "average": _average(_minutes(t.created_at, t.resolved_at) for t in tickets),
        },
        "departments": per_department,
        "stores": per_store,
        "types": types.most_common(),
        "by_day": [(day, by_day.get(day, 0)) for day in days_list],
        "busiest": max(by_day.values(), default=0),
    }
