"""Google country setting shared by the search and place requests."""

from __future__ import annotations

import os

ENV_REGION = "GMAPS_GL"


def google_region() -> str:
    """Two-letter country for Google's ``gl=`` parameter: ``GMAPS_GL``, else ``us``."""
    return os.environ.get(ENV_REGION, "").strip().lower() or "us"
