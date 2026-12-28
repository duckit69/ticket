"""
Workflows ("processes") edited by department managers, without the admin.

The page edits the newest version of a process: the draft if there is one,
else a copy of the published version. "Save draft" keeps it for later;
"Publish" makes it the version new tickets use. Tickets already sent keep the
steps they were created with (see apps/workflows/models.py).

The browser sends the form and the steps as JSON (static/web/workflow.js):
    steps = [{"name", "target": "team:IT" | "store", "with_previous": bool,
              "skippable": bool, "fields": [...]}]
    request_fields = [...]      same field format as apps/workflows/fields.py
"""

import json
import re
import unicodedata

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify
from django.utils.translation import gettext as _

from apps.accounts.models import Team
from apps.helpdesk.access import can_edit_workflow, is_department_manager, managed_departments
from apps.workflows.fields import FIELD_TYPES, SIMPLE_TYPES, validate_field_spec
from apps.workflows.models import StepDefinition, TemplateVersion, WorkflowTemplate

STORE = "store"


@login_required
def workflow_list(request):
    if not is_department_manager(request.user):
        raise PermissionDenied
    templates = WorkflowTemplate.objects.select_related("owner_team").order_by("name")
    rows = []
    for template in templates:
        published = template.current_version()
        draft = template.versions.filter(published_at__isnull=True).order_by("-number").first()
        rows.append(
            {
                "template": template,
                "published": published,
                "draft": draft,
                "route": _route_names(published or draft),
                "can_edit": can_edit_workflow(request.user, template),
            }
        )
    return render(request, "web/manage/workflows.html", {"rows": rows, "section": "workflows"})


@login_required
def workflow_edit(request, key=None):
    if not is_department_manager(request.user):
        raise PermissionDenied
    template = get_object_or_404(WorkflowTemplate, key=key) if key else None
    if template and not can_edit_workflow(request.user, template):
        raise PermissionDenied
    owners = managed_departments(request.user).order_by("name")
    version = _working_version(template)

    if request.method == "POST":
        try:
            template = _save(request, template, owners)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
            initial = _posted_state(request.POST)
        else:
            if request.POST.get("publish"):
                messages.success(request, _("Published. New tickets use this version."))
            else:
                messages.success(request, _("Draft saved. Publish it when it is ready."))
            return redirect("web:workflow", key=template.key)
    else:
        initial = _state(template, version)

    return render(
        request,
        "web/manage/workflow_edit.html",
        {
            "template": template,
            "version": version,
            "published": template.current_version() if template else None,
            "initial": initial,
            "owners": owners,
            "targets": [
                {"value": f"team:{t.code}", "label": t.name}
                for t in Team.objects.filter(kind=Team.Kind.DEPARTMENT, is_active=True).order_by(
                    "name"
                )
            ],
            "started_by": WorkflowTemplate.StartedBy.choices,
            "field_types": _field_type_labels(),
            "texts": {
                "addQuestion": _("Add a question"),
                "addColumn": _("Add a column"),
                "noFields": _("No form at this step"),
                "fields": _("Form at this step (%(n)s)"),
                "sender": _("Sender"),
                "store": _("the store"),
                "choose": _("to choose"),
            },
            "section": "workflows",
        },
    )


# --- Reading ------------------------------------------------------------------------


def _working_version(template):
    if template is None:
        return None
    return template.versions.order_by("-number").first()


def _state(template, version) -> dict:
    """What the editor starts from."""
    if template is None:
        return {
            "name": "",
            "description": "",
            "started_by": WorkflowTemplate.StartedBy.ANYONE,
            "is_confidential": False,
            "is_active": True,
            "owner": "",
            "notes": "",
            "request_fields": [],
            "steps": [
                {"name": "", "target": "", "with_previous": False, "skippable": False, "fields": []}
            ],
        }
    steps, previous = [], None
    for step in version.steps.select_related("team") if version else []:
        steps.append(
            {
                "name": step.name,
                "target": STORE if step.goes_to_ticket_store else f"team:{step.team.code}",
                "with_previous": previous is not None and step.position == previous,
                "skippable": step.skippable,
                "fields": step.fields,
            }
        )
        previous = step.position
    return {
        "name": template.name,
        "description": template.description,
        "started_by": template.started_by,
        "is_confidential": template.is_confidential,
        "is_active": template.is_active,
        "owner": template.owner_team.code if template.owner_team else "",
        "notes": "",
        "request_fields": version.request_fields if version else [],
        "steps": steps,
    }


def _posted_state(post) -> dict:
    """After an error, show what the manager had typed."""
    return {
        "name": post.get("name", ""),
        "description": post.get("description", ""),
        "started_by": post.get("started_by", WorkflowTemplate.StartedBy.ANYONE),
        "is_confidential": post.get("is_confidential") == "on",
        "is_active": post.get("is_active") == "on",
        "owner": post.get("owner", ""),
        "notes": post.get("notes", ""),
        "request_fields": _json(post.get("request_fields"), []),
        "steps": _json(post.get("steps"), []),
    }


def _route_names(version) -> list[str]:
    if version is None:
        return []
    names, last = [], None
    for step in version.steps.select_related("team"):
        label = _("the store") if step.goes_to_ticket_store else step.team.name
        if step.position == last:
            names[-1] += f" + {label}"
        else:
            names.append(label)
        last = step.position
    return names


# --- Saving --------------------------------------------------------------------------


def _json(raw, default):
    try:
        value = json.loads(raw or "")
    except ValueError:
        return default
    return value if isinstance(value, list) else default


@transaction.atomic
def _save(request, template, owners):
    post = request.POST
    name = " ".join(post.get("name", "").split())[:120]
    if not name:
        raise ValidationError(_("Give the process a name."))
    started_by = post.get("started_by")
    if started_by not in WorkflowTemplate.StartedBy.values:
        raise ValidationError(_("Choose who can send it."))
    owner = owners.filter(code=post.get("owner")).first()
    if owner is None and not request.user.is_superuser:
        raise ValidationError(_("Choose the department that manages this process."))

    request_fields = _clean_fields(_json(post.get("request_fields"), []), _("Request form"))
    steps = _clean_steps(_json(post.get("steps"), []))

    if template is None:
        template = WorkflowTemplate(key=_unique_key(name))
    template.name = name
    template.description = post.get("description", "").strip()
    template.started_by = started_by
    template.is_confidential = post.get("is_confidential") == "on"
    template.is_active = post.get("is_active") == "on"
    template.owner_team = owner
    template.save()

    draft = template.versions.filter(published_at__isnull=True).order_by("-number").first()
    if draft is None:
        last = template.versions.order_by("-number").first()
        draft = TemplateVersion(template=template, number=(last.number + 1) if last else 1)
    draft.request_fields = request_fields
    draft.notes = post.get("notes", "").strip()[:200]
    draft.save()
    draft.steps.all().delete()
    position = -1
    for step in steps:
        if not step["with_previous"] or position < 0:
            position += 1
        StepDefinition.objects.create(
            version=draft,
            position=position,
            name=step["name"],
            team=step["team"],
            goes_to_ticket_store=step["team"] is None,
            fields=step["fields"],
            skippable=step["skippable"],
        )
    if post.get("publish"):
        if _same_as_published(template, draft):
            draft.delete()  # nothing changed: keep the published version
        else:
            draft.publish()
    return template


def _same_as_published(template, draft) -> bool:
    published = template.current_version()
    if published is None:
        return False

    def shape(version):
        return (
            version.request_fields,
            [
                (s.position, s.name, s.team_id, s.goes_to_ticket_store, s.fields, s.skippable)
                for s in version.steps.all()
            ],
        )

    return shape(published) == shape(draft)


def _clean_steps(raw: list) -> list[dict]:
    if not raw:
        raise ValidationError(_("Add at least one step."))
    steps = []
    for number, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise ValidationError(_("Step %(n)d is not valid.") % {"n": number})
        name = " ".join(str(item.get("name", "")).split())[:120]
        target = item.get("target", "")
        if target == STORE:
            team = None
        else:
            code = target.removeprefix("team:")
            team = Team.objects.filter(code=code, is_active=True).first() if code else None
            if team is None:
                raise ValidationError(_("Step %(n)d: choose who does it.") % {"n": number})
        if not name:
            name = _("the store") if team is None else team.name
        steps.append(
            {
                "name": name,
                "team": team,
                "with_previous": bool(item.get("with_previous")) and number > 1,
                "skippable": bool(item.get("skippable")),
                "fields": _clean_fields(item.get("fields") or [], _("Step %(n)d") % {"n": number}),
            }
        )
    return steps


def _clean_fields(raw: list, where: str, allowed=FIELD_TYPES) -> list[dict]:
    """Give every field a stable name, keep only known keys, then check it."""
    if not isinstance(raw, list):
        raise ValidationError(f"{where}: " + _("the form is not valid."))
    fields, used = [], set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        label = " ".join(str(item.get("label", "")).split())[:120]
        if not label:
            raise ValidationError(f"{where}: " + _("every question needs a label."))
        kind = item.get("type", "text") if item.get("type") in allowed else "text"
        name = str(item.get("name") or "")
        if not re.fullmatch(r"[a-z0-9_]{1,40}", name):
            name = _field_name(label)
        base, counter = name, 2
        while name in used:
            name = f"{base}_{counter}"
            counter += 1
        used.add(name)
        field = {"name": name, "label": label, "type": kind, "required": bool(item.get("required"))}
        if kind == "choice":
            choices = [str(c).strip() for c in item.get("choices") or [] if str(c).strip()]
            field["choices"] = choices
        if kind == "rows":
            field["columns"] = _clean_fields(
                item.get("columns") or [], f"{where} – {label}", allowed=SIMPLE_TYPES
            )
        fields.append(field)
    try:
        validate_field_spec(fields)
    except ValidationError as error:
        raise ValidationError(f"{where}: " + " ".join(error.messages)) from error
    return fields


def _field_name(label: str) -> str:
    plain = unicodedata.normalize("NFKD", label)
    plain = "".join(c for c in plain if not unicodedata.combining(c)).lower()
    name = re.sub(r"[^a-z0-9]+", "_", plain).strip("_")[:40]
    return name or "field"


def _unique_key(name: str) -> str:
    base = slugify(name)[:40] or "process"
    key, counter = base, 2
    while WorkflowTemplate.objects.filter(key=key).exists():
        key = f"{base}-{counter}"
        counter += 1
    return key


def _field_type_labels() -> list[dict]:
    return [
        {"value": "text", "label": _("Short text")},
        {"value": "textarea", "label": _("Long text")},
        {"value": "email", "label": _("E-mail")},
        {"value": "date", "label": _("Date")},
        {"value": "number", "label": _("Number")},
        {"value": "choice", "label": _("List of choices")},
        {"value": "checkbox", "label": _("Yes / no")},
        {"value": "rows", "label": _("Table (several lines)")},
    ]
