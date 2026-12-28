"""A release may select a closed, finite set of workspace read connections.

The public build ships without a selection. A future approved deployment must
provide its own private input. There is no request, flag or environment fallback.
"""

from __future__ import annotations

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


@dataclass(frozen=True)
class Trial:
    """Each seat names a person, workspace and public client together.

    An empty set leaves only management. Shortening issuance does not end
    an existing unexpired access credential. A new window excludes grants
    created before it. Never reuse a window after an emergency shutdown.
    """

    seats: frozenset[tuple[str, str, str]] = field(repr=False)
    opens: datetime
    issue_until: datetime
    read_until: datetime

    def __post_init__(self):
        if (
            not isinstance(self.seats, frozenset)
            or any(
                not isinstance(t, datetime) or t.utcoffset() is None
                for t in (self.opens, self.issue_until, self.read_until)
            )
            or not self.opens <= self.issue_until <= self.read_until
        ):
            raise ValueError("Invalid workspace trial")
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


# Enrollment, resource access and management are all absent in this release.
RELEASE: Trial | None = None
