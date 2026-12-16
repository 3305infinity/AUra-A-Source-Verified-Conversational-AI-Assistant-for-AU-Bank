"""Settings dependency.

Routes and dependencies must read the settings the application was *built*
with, not the global singleton. Reaching for `get_settings()` inside a request
handler ignores any configuration passed to `create_app`, which makes the
factory's `settings` parameter a lie and leaves tests running against whatever
`.env` happens to be on disk.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from app.core.config import Settings, get_settings


def get_app_settings(request: Request) -> Settings:
    """Return the settings bound to this application instance."""
    settings = getattr(request.app.state, "settings", None)
    if settings is None:
        return get_settings()
    return settings


AppSettings = Annotated[Settings, Depends(get_app_settings)]
