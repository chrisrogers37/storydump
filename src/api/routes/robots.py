"""`/robots.txt` for the API's host: every crawler is asked to stay off every
path.

The API serves no page for a search index (the pages people read are the
front end's), so the answer is one constant. Like `/health`, it takes no
principal, opens no connection and touches no rate counter, and it passes
through the same middleware as every other route. It is left out of the
OpenAPI document, which describes the API, not the host.
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

router = APIRouter()

#: What a crawler reads at `/robots.txt`: no path on this host is for indexing.
ROBOTS_TXT = "User-agent: *\nDisallow: /\n"


@router.get("/robots.txt", include_in_schema=False)
async def robots_txt() -> PlainTextResponse:
    return PlainTextResponse(ROBOTS_TXT)
