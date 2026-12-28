"""Existing processes: the first department of the current route manages it."""

from django.db import migrations


def set_owners(apps, schema_editor):
    WorkflowTemplate = apps.get_model("workflows", "WorkflowTemplate")
    for template in WorkflowTemplate.objects.filter(owner_team__isnull=True):
        version = (
            template.versions.filter(published_at__isnull=False).order_by("-number").first()
            or template.versions.order_by("-number").first()
        )
        if version is None:
            continue
        step = (
            version.steps.filter(team__isnull=False, team__kind="department")
            .order_by("position", "id")
            .first()
        )
        if step:
            template.owner_team_id = step.team_id
            template.save(update_fields=["owner_team"])


class Migration(migrations.Migration):
    dependencies = [("workflows", "0005_workflowtemplate_owner_team")]
    operations = [migrations.RunPython(set_owners, migrations.RunPython.noop)]
