"""Resolves `dashboard.icon` slugs to icon files cached next to the dashboard HTML.

Lookup order per slug (first hit wins, downloaded once and then served locally):
  1. selfh.st icons SVG  (full-colour, broad self-hosted app coverage)
  2. selfh.st icons PNG  (some apps only ship a PNG)
  3. selfh.st icons WebP (the CDN refuses some PNGs; WebP always exists)
  4. Simple Icons SVG    (monochrome brand icons; rendered with theme inversion)

A file you drop into the icons directory yourself as `<slug>.svg` / `.png` / `.webp`
takes precedence over any download, so custom icons need no code change.
"""
import os
import re
import time

import requests

from config import DASHBOARD_HTML_PATH
from fsutil import atomic_write

ICON_DIR = os.path.join(os.path.dirname(DASHBOARD_HTML_PATH), "icons")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
MAX_ICON_BYTES = 512 * 1024
RETRY_AFTER_SECONDS = 3600  # don't re-hit the CDNs on every sync for slugs that failed

# (local filename template, download URL template, monochrome?)
SOURCES = [
    ("{slug}.svg", "https://cdn.jsdelivr.net/gh/selfhst/icons@main/svg/{slug}.svg", False),
    ("{slug}.png", "https://cdn.jsdelivr.net/gh/selfhst/icons@main/png/{slug}.png", False),
    ("{slug}.webp", "https://cdn.jsdelivr.net/gh/selfhst/icons@main/webp/{slug}.webp", False),
    ("si-{slug}.svg", "https://cdn.simpleicons.org/{slug}", True),
]

_failed_at = {}  # local filename -> time of last failed download


def _looks_valid(filename, content):
    if not content or len(content) > MAX_ICON_BYTES:
        return False
    if filename.endswith(".svg"):
        return b"<svg" in content[:2048]
    if filename.endswith(".webp"):
        return content[:4] == b"RIFF" and content[8:12] == b"WEBP"
    return content.startswith(b"\x89PNG")


def _download(filename, url):
    if time.time() - _failed_at.get(filename, 0) < RETRY_AFTER_SECONDS:
        return False
    try:
        res = requests.get(url, timeout=5)
        if res.status_code == 200 and _looks_valid(filename, res.content):
            atomic_write(os.path.join(ICON_DIR, filename), res.content)
            print(f"Cached dashboard icon {filename}")
            return True
    except requests.RequestException as e:
        print(f"Icon download failed for {url}: {e}")
    _failed_at[filename] = time.time()
    return False


def resolve_icon(slug):
    """Returns {"src": <path relative to the dashboard>, "mono": bool}, or None if no icon is available."""
    slug = (slug or "").strip().lower()
    if not SLUG_RE.match(slug):  # label is untrusted input: also guards against path traversal
        return None

    # Prefer anything already on disk (including hand-placed custom icons) before downloading.
    for name_tpl, _, mono in SOURCES:
        filename = name_tpl.format(slug=slug)
        if os.path.isfile(os.path.join(ICON_DIR, filename)):
            return {"src": f"icons/{filename}", "mono": mono}

    for name_tpl, url_tpl, mono in SOURCES:
        filename = name_tpl.format(slug=slug)
        if _download(filename, url_tpl.format(slug=slug)):
            return {"src": f"icons/{filename}", "mono": mono}
    return None
