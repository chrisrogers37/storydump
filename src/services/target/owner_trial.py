"""A release may select a closed, finite set of workspace read connections.

The public build ships without a selection. A future approved deployment must
provide its own private input. There is no request, flag or environment fallback.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from src.services.target import vocabulary

WEB_ORIGIN = "https://storydump.app"
LOOPBACK = "http://127.0.0.1/callback"
CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"


@dataclass(frozen=True)
class PublicClient:
    label: str
    client_id: str
    audience: str
    redirect_uri: str


CLIENTS = (
    PublicClient("CLI", vocabulary.OWNER_CLI_CLIENT_ID, "cli", LOOPBACK),
    PublicClient("Claude", "storydump-claude", "mcp", CLAUDE_CALLBACK),
    PublicClient("Codex", "storydump-codex", "mcp", LOOPBACK),
)


def _canonical_v4(raw: str) -> bool:
    try:
        parsed = UUID(raw)
    except ValueError:
        return False
    return parsed.version == 4 and str(parsed) == raw


@dataclass(frozen=True)
class BoundPair:
    """One opaque pair in an explicitly packaged private API."""

    context: str = field(repr=False)
    digest: str = field(repr=False)

    def __post_init__(self):
        if not re.fullmatch(
            r"sd1:[0-9a-f]{40}:[0-9a-f-]{36}:[0-9a-f-]{36}:[1-9][0-9]{9}", self.context
        ):
            raise ValueError
        for raw in self.context.split(":")[2:4]:
            if not _canonical_v4(raw):
                raise ValueError
        if not re.fullmatch("[0-9a-f]{64}", self.digest):
            raise ValueError

    def __contains__(self, seat: tuple[str, str, str]) -> bool:
        user, workspace, client = seat
        if client not in (vocabulary.OWNER_CLI_CLIENT_ID, "storydump-codex"):
            return False
        if not _canonical_v4(user) or not _canonical_v4(workspace):
            return False
        raw = f"{self.context}:{user}:{workspace}".encode("ascii")
        return hmac.compare_digest(self.digest, hashlib.sha256(raw).hexdigest())


@dataclass(frozen=True)
class Trial:
    """Each seat names a person, workspace and public client together.

    An empty set leaves only management. Shortening issuance does not end
    an existing unexpired access credential. A new window excludes grants
    created before it. Never reuse a window after an emergency shutdown.
    """

    seats: frozenset[tuple[str, str, str]] | BoundPair = field(repr=False)
    opens: datetime
    issue_until: datetime
    read_until: datetime

    def __post_init__(self):
        if (
            not isinstance(self.seats, (frozenset, BoundPair))
            or any(
                not isinstance(t, datetime) or t.utcoffset() is None
                for t in (self.opens, self.issue_until, self.read_until)
            )
            or not self.opens <= self.issue_until <= self.read_until
        ):
            raise ValueError("Invalid workspace trial")
        if isinstance(self.seats, BoundPair):
            return
        for person, workspace, client in self.seats:
            if (
                str(UUID(person)) != person
                or str(UUID(workspace)) != workspace
                or client not in {c.client_id for c in CLIENTS}
            ):
                raise ValueError("Invalid workspace trial seat")

    def permits(self, person, workspace, client_id, *, created_at, now, issuing):
        return (
            (str(person), str(workspace), client_id) in self.seats
            and self.opens <= created_at <= now
            and now < (self.issue_until if issuing else self.read_until)
        )


# An approved private launcher sets this in memory before importing the app.
# The ordinary build has no selection and never reads participant data.
RELEASE: str | None = None
