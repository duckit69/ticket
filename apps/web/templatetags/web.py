"""
Small helpers for the web templates.

  {% icon "bell" %}             inline SVG icon (Lucide, ISC licence), 18 px, takes the text colour
  {{ user|initials }}           "Sami Benali" -> "SB"
  {{ text|tint }}               a stable colour number 0-7 for avatars and tags
  {{ moment|waited }}           "12 min", "3 h 05", "2 j"
  {{ moment|ago }}              "just now", "12 min ago"
  {{ bytes|size }}              "12 KB", "1.4 MB"
  {{ moment|is_late }}          True after a day
"""

import hashlib
import re
from functools import cache
from pathlib import Path

from django import template
from django.utils import formats, timezone
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _

from apps.tickets.board import LATE_AFTER_MINUTES, short_duration

register = template.Library()
ICONS = Path(__file__).resolve().parent.parent / "icons"
TINTS = 8


# Some copy tools add a signature block (C2PA) to SVG files: 8 KB per icon, inlined many
# times per page. Only the drawing is kept.
_METADATA = re.compile(r"<metadata>.*?</metadata>|\s*xmlns:c2pa=\"[^\"]*\"", re.S)


@cache
def _svg(name: str) -> str:
    return _METADATA.sub("", (ICONS / f"{name}.svg").read_text()).strip()


@register.simple_tag
def icon(name: str, size: int = 18) -> str:
    svg = _svg(name).replace(
        "<svg ", f'<svg class="icon" width="{size}" height="{size}" aria-hidden="true" ', 1
    )
    return mark_safe(svg)  # noqa: S308  (our own files, not user input)


@register.filter
def initials(user) -> str:
    if user is None or user == "":
        return ""
    raw = user if isinstance(user, str) else (user.get_full_name() or user.username)
    name = raw.replace(".", " ").replace("_", " ")
    parts = [part for part in name.split() if part]
    letters = "".join(part[0] for part in parts[:2]) if len(parts) > 1 else name[:2]
    return letters.upper()


@register.filter
def tint(value) -> int:
    digest = hashlib.md5(str(value).encode(), usedforsecurity=False).digest()
    return digest[0] % TINTS


def minutes_since(moment) -> int:
    if moment is None:
        return 0
    return max(int((timezone.now() - moment).total_seconds() // 60), 0)


@register.filter
def waited(moment) -> str:
    return short_duration(minutes_since(moment))


@register.filter
def size(num_bytes) -> str:
    """12 KB / 1.4 MB, in the reader's language (Ko / Mo in French)."""
    kilobytes = max(1, round((num_bytes or 0) / 1024))
    if kilobytes < 1024:
        return _("%(n)s KB") % {"n": kilobytes}
    megabytes = formats.number_format(round(kilobytes / 1024, 1), decimal_pos=1)
    return _("%(n)s MB") % {"n": megabytes}


@register.filter
def ago(moment) -> str:
    """ "just now" under a minute, else "12 min ago"."""
    minutes = minutes_since(moment)
    if minutes < 1:
        return _("just now")
    return _("%(t)s ago") % {"t": short_duration(minutes)}


@register.filter
def is_late(moment) -> bool:
    return minutes_since(moment) >= LATE_AFTER_MINUTES


@register.filter
def get(mapping, key):
    return mapping.get(key) if mapping else None


@register.filter
def duration(minutes) -> str:
    """A number of minutes as 12 min, 3 h 05 or 2 d; a dash when unknown."""
    if minutes is None or minutes == "":
        return "–"
    return short_duration(int(minutes))
