"""When an attachment is deleted from the database, delete its file too."""

from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import Attachment


@receiver(post_delete, sender=Attachment)
def delete_file(sender, instance, **kwargs):
    # wait for the commit: if the transaction is rolled back the file must stay
    transaction.on_commit(lambda: instance.file.delete(save=False))
