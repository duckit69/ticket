"""
Who may download a ticket file, and how it is sent.

  - anyone who can see the ticket, except: files of internal notes are only
    for people working on the ticket (never the requester);
  - pictures may be shown inline (?inline=1); all other files are downloaded;
  - headers stop the browser from guessing the type or running anything in the file.
"""

from urllib.parse import quote

from django.http import FileResponse, Http404

from .models import Attachment
from .queries import is_handler, visible_tickets


def attachment_for(user, attachment_id) -> Attachment:
    """The attachment if this user may download it, else 404 (we do not say it exists)."""
    attachment = (
        Attachment.objects.select_related("ticket")
        .filter(pk=attachment_id, ticket__in=visible_tickets(user).values("pk"))
        .first()
    )
    if attachment is None:
        raise Http404
    if attachment.is_internal and not is_handler(user, attachment.ticket):
        raise Http404
    return attachment


def file_response(attachment: Attachment, inline: bool = False) -> FileResponse:
    try:
        handle = attachment.file.open("rb")
    except FileNotFoundError:
        raise Http404 from None
    show_inline = inline and attachment.inline
    response = FileResponse(handle, content_type=attachment.content_type)
    disposition = "inline" if show_inline else "attachment"
    response["Content-Disposition"] = f"{disposition}; filename*=UTF-8''{quote(attachment.name)}"
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; sandbox"
    response["Cache-Control"] = "private, max-age=3600"
    return response
