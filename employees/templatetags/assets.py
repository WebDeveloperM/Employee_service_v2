"""{% asset 'app/app.css' %} -> /static/app/app.css?v=<content hash>.

The hash changes only when the file content changes, so nginx can let browsers cache /static/ for a year
(nginx.standalone.conf) and a new deploy is still picked up at once. Works with DEBUG on (the manifest storage
ignores hashed names under DEBUG, which is why it is not used here).

The hash is taken from the file that is really served. nginx serves the collectstatic output (STATIC_ROOT), which
is refreshed only when the container restarts. The sources change as soon as the code is pulled. Hashing the source
gave the new ?v= while nginx still sent the old file, and browsers kept that old file for a year under the new URL.
In 2026-12, an app.css without the language switcher's classes broke the switcher until Ctrl+F5.
"""
import hashlib
import os

from django import template
from django.conf import settings
from django.contrib.staticfiles import finders
from django.templatetags.static import static

register = template.Library()

# Part of every ?v= value. Bump it to make all browsers refetch every asset:
# '2' — the first deploy of nginx's one-year "immutable" caching also attached it to 404 responses, so a browser that
#       once got a 404 for /static/app/app.css?v=<hash> kept it for a year under exactly that URL;
# '3' — the source-hash race described above left the old app.css cached under the new URLs.
# New value = new URLs = nothing stale.
ASSET_VERSION = '3'

_digests = {}   # path -> ((file, mtime_ns, size, version), digest)


def served_file(path):
    """The file nginx sends for /static/<path>: its collectstatic copy if there is one, otherwise the source.

    Under DEBUG runserver serves the sources (STATIC_ROOT may hold an old copy there), so the source is used.
    """
    if not settings.DEBUG and settings.STATIC_ROOT:
        collected = os.path.join(settings.STATIC_ROOT, path)
        if os.path.isfile(collected):
            return collected
    return finders.find(path)


def content_digest(path):
    found = served_file(path)
    if not found:
        return ''
    try:
        stat = os.stat(found)
    except OSError:
        return ''
    signature = (found, stat.st_mtime_ns, stat.st_size, ASSET_VERSION)
    cached = _digests.get(path)
    if cached is not None and cached[0] == signature:
        return cached[1]
    with open(found, 'rb') as handle:
        digest = hashlib.md5(ASSET_VERSION.encode() + handle.read(), usedforsecurity=False).hexdigest()[:12]
    _digests[path] = (signature, digest)
    return digest


@register.simple_tag
def asset(path):
    url = static(path)
    digest = content_digest(path)
    return f'{url}?v={digest}' if digest else url
