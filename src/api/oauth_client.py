"""The one settings read every OAuth leaf shares: turn a provider's
(id, secret) settings and a registered callback path into
``(client_id, client_secret, redirect_uri)``, or refuse with a 503 that names
what is missing. A leg that is not configured never half-works.

`google_client` and `instagram_client` are the leaves; each names its own
settings and callback path and delegates here, so the refusal shape and the
redirect-URI join exist once.
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit

from fastapi import HTTPException

from src.config.settings import settings
from src.services.target.vocabulary import is_production

BASE_SETTING = "WEB_APP_URL"


def configured(
    *, label: str, id_setting: str, secret_setting: str, callback_path: str
) -> tuple[str, str, str]:
    missing = [
        name
        for name in (id_setting, secret_setting, BASE_SETTING)
        if not getattr(settings, name, None)
    ]
    if missing:
        raise HTTPException(
            status_code=503,
            detail=f"{label} oauth not configured: set {', '.join(missing)}",
        )
    base = getattr(settings, BASE_SETTING).rstrip("/")
    try:
        parts = urlsplit(base)
        hostname = parts.hostname
        parts.port  # validate the optional port
    except ValueError:
        hostname = None
    if (
        not hostname
        or any(char.isspace() or char == "\\" for char in base)
        or (
            parts.username is not None
            or parts.password is not None
            or parts.path
            or parts.query
            or parts.fragment
            or not (
                parts.scheme == "https"
                or (
                    parts.scheme == "http"
                    and hostname in {"localhost", "127.0.0.1", "::1"}
                    and not is_production(os.environ)
                )
            )
        )
    ):
        raise HTTPException(
            status_code=503,
            detail="WEB_APP_URL must be an HTTPS origin (HTTP loopback is for local development)",
        )
    return (
        getattr(settings, id_setting),
        getattr(settings, secret_setting),
        f"{base}{callback_path}",
    )
