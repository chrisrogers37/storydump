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
import re

from fastapi import HTTPException
from pydantic import AnyHttpUrl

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
    if not _canonical_web_origin(base):
        raise HTTPException(
            status_code=503,
            detail=(
                "WEB_APP_URL must be a canonical HTTPS origin with a lowercase ASCII host"
                " and no default port (HTTP loopback is for local development)"
            ),
        )
    return (
        getattr(settings, id_setting),
        getattr(settings, secret_setting),
        f"{base}{callback_path}",
    )


_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _canonical_web_origin(base: str) -> bool:
    """Accept the serialized browser origin used by both CORS and the relay."""
    try:
        url = AnyHttpUrl(base)
    except ValueError:
        return False
    host = url.host
    if not host:
        return False
    if url.scheme == "http" and (
        is_production(os.environ) or host not in {"localhost", "127.0.0.1", "[::1]"}
    ):
        return False
    # The URL parser normalizes IP literals and internationalized hosts. DNS
    # labels also follow the hostname rules required by the provider setup.
    if not host.startswith("[") and (
        len(host) > 253
        or not all(_DNS_LABEL.fullmatch(label) for label in host.split("."))
    ):
        return False
    default_port = 443 if url.scheme == "https" else 80
    authority = host if url.port == default_port else f"{host}:{url.port}"
    return base == f"{url.scheme}://{authority}"
