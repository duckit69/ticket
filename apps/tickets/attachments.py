"""
Checking uploaded files before they are stored.

Rules (settings: MAX_UPLOAD_MB, MAX_FILES_PER_UPLOAD):
  - only the types below, recognised by their extension AND by their first bytes,
    so a renamed .exe or an HTML page posing as a .png is refused;
  - each file at most MAX_UPLOAD_MB;
  - the file is stored under a random name; the original name is only shown and
    used for the download, cleaned of paths and odd characters.
Pictures that browsers display safely (jpg, png, gif, webp) can be shown inline;
everything else is always downloaded, never opened in the page.
"""

import os
import re
import unicodedata

from django.conf import settings
from django.utils.translation import gettext as _

from .errors import InvalidData

ZIP = b"PK\x03\x04"
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # old Word/Excel files


def _starts(*signatures):
    return lambda head: any(head.startswith(sig) for sig in signatures)


def _webp(head: bytes) -> bool:
    return head[:4] == b"RIFF" and head[8:12] == b"WEBP"


def _heic(head: bytes) -> bool:
    return head[4:8] == b"ftyp" and head[8:12] in {b"heic", b"heix", b"mif1", b"msf1", b"hevc"}


def _text(head: bytes) -> bool:
    if b"\x00" in head:
        return False
    for encoding in ("utf-8", "cp1252"):
        try:
            head.decode(encoding)
            return True
        except UnicodeDecodeError:
            continue
    return False


# extension -> (content type, check of the first bytes, can be shown inline)
ALLOWED = {
    ".jpg": ("image/jpeg", _starts(b"\xff\xd8\xff"), True),
    ".jpeg": ("image/jpeg", _starts(b"\xff\xd8\xff"), True),
    ".png": ("image/png", _starts(b"\x89PNG\r\n\x1a\n"), True),
    ".gif": ("image/gif", _starts(b"GIF87a", b"GIF89a"), True),
    ".webp": ("image/webp", _webp, True),
    ".heic": ("image/heic", _heic, False),
    ".pdf": ("application/pdf", _starts(b"%PDF-"), False),
    ".docx": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        _starts(ZIP),
        False,
    ),
    ".xlsx": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        _starts(ZIP),
        False,
    ),
    ".pptx": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        _starts(ZIP),
        False,
    ),
    ".doc": ("application/msword", _starts(OLE), False),
    ".xls": ("application/vnd.ms-excel", _starts(OLE), False),
    ".csv": ("text/csv", _text, False),
    ".txt": ("text/plain", _text, False),
}

ACCEPT = ",".join(sorted(ALLOWED))  # for <input type="file" accept="...">


def max_bytes() -> int:
    return settings.MAX_UPLOAD_MB * 1024 * 1024


def clean_name(name: str) -> str:
    """'C:\\fakepath\\Photo caisse (1).JPG' -> 'Photo caisse (1).jpg' (no path, safe characters)."""
    name = unicodedata.normalize("NFC", os.path.basename(name.replace("\\", "/")))
    stem, extension = os.path.splitext(name)
    stem = re.sub(r"[^\w\s().,'-]", "", stem, flags=re.UNICODE).strip(" .") or "file"
    return f"{stem[:120]}{extension.lower()}"


def check_upload(upload) -> tuple[str, str, bool]:
    """
    Validate one uploaded file. Returns (clean original name, content type, inline).
    Raises InvalidData with the reason, naming the file.
    """
    name = clean_name(upload.name or "")
    extension = os.path.splitext(name)[1]
    if extension not in ALLOWED:
        raise InvalidData(
            _("%(name)s: this type of file is not accepted.") % {"name": name},
            {"files": _("Accepted: photos, PDF, Word, Excel, PowerPoint, CSV and text files.")},
        )
    if upload.size > max_bytes():
        raise InvalidData(
            _("%(name)s is larger than %(mb)d MB.") % {"name": name, "mb": settings.MAX_UPLOAD_MB},
            {"files": _("Too large.")},
        )
    if upload.size == 0:
        raise InvalidData(_("%(name)s is empty.") % {"name": name}, {"files": _("Empty.")})

    content_type, looks_right, inline = ALLOWED[extension]
    head = upload.read(2048)
    upload.seek(0)
    if not looks_right(head):
        raise InvalidData(
            _("%(name)s does not look like a real %(ext)s file.")
            % {"name": name, "ext": extension},
            {"files": _("Content does not match the extension.")},
        )
    return name, content_type, inline


def check_uploads(uploads) -> list[tuple]:
    uploads = [upload for upload in uploads or [] if upload]
    if len(uploads) > settings.MAX_FILES_PER_UPLOAD:
        raise InvalidData(
            _("At most %(n)d files at a time.") % {"n": settings.MAX_FILES_PER_UPLOAD},
            {"files": _("Too many files.")},
        )
    return [(upload, *check_upload(upload)) for upload in uploads]
