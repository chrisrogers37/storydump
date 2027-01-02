"""One persistent read selection, shared by authorization and delivery."""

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


_CLI = PublicClient("CLI", vocabulary.OWNER_CLI_CLIENT_ID, "cli", LOOPBACK)
_CODEX = PublicClient("Codex", "storydump-codex", "mcp", LOOPBACK)
HOSTED_CLIENTS = (_CLI, _CODEX)
_HOSTED_CLIENT_IDS = frozenset(c.client_id for c in HOSTED_CLIENTS)


# Additional registration used only by explicitly injected test profiles.
CLIENTS = (
    _CLI,
    PublicClient("Claude", "storydump-claude", "mcp", CLAUDE_CALLBACK),
    _CODEX,
)
_CLIENT_IDS = frozenset(c.client_id for c in CLIENTS)


def _canonical_v4(raw: str) -> bool:
    try:
        parsed = UUID(raw)
    except ValueError:
        return False
    return parsed.version == 4 and str(parsed) == raw


@dataclass(frozen=True)
class BoundPair:
    """One opaque pair in a single production API service."""

    context: str = field(repr=False)
    digest: str = field(repr=False)

    def __post_init__(self):
        if not re.fullmatch(
            r"sd[23]:[0-9a-f-]{36}:[0-9a-f-]{36}:[1-9][0-9]{9}", self.context
        ):
            raise ValueError
        for raw in self.context.split(":")[1:3]:
            if not _canonical_v4(raw):
                raise ValueError
        if not re.fullmatch("[0-9a-f]{64}", self.digest):
            raise ValueError

    def __contains__(self, seat: tuple[str, str, str]) -> bool:
        user, workspace, client = seat
        if client not in _HOSTED_CLIENT_IDS:
            return False
        if not _canonical_v4(user) or not _canonical_v4(workspace):
            return False
        raw = f"{self.context}:{user}:{workspace}".encode("ascii")
        return hmac.compare_digest(self.digest, hashlib.sha256(raw).hexdigest())


@dataclass(frozen=True)
class Enrollment:
    """A generation excludes all earlier consents. Empty seats keep withdrawal.

    Only synthetic profiles may impose additional issuance and read limits.
    Production expiration comes from the session and credential records.
    """

    seats: frozenset[tuple[str, str, str]] | BoundPair = field(repr=False)
    opens: datetime
    issue_until: datetime | None = None
    read_until: datetime | None = None
    # Additional independently sealed contracts on the same eligibility generation.
    extensions: tuple[str, ...] = ()

    @property
    def contracts(self) -> tuple[str, ...]:
        return (self.contract, *self.extensions)

    @property
    def contract(self) -> str:
        if isinstance(self.seats, BoundPair):
            return self.seats.context.split(":", 1)[0]
        return "sd2"

    @property
    def clients(self) -> tuple[PublicClient, ...]:
        return HOSTED_CLIENTS if isinstance(self.seats, BoundPair) else CLIENTS

    def __post_init__(self):
        if (
            not isinstance(self.seats, (frozenset, BoundPair))
            or not isinstance(self.opens, datetime)
            or self.opens.utcoffset() is None
            or (self.issue_until is None) != (self.read_until is None)
        ):
            raise ValueError("Invalid workspace selection")
        if self.extensions != () and not (
            self.contract == "sd3"
            and self.extensions
            == tuple(v for v in ("sd4", "sd5", "sd6") if v in self.extensions)
        ):
            raise ValueError("Invalid additional contract")
        if self.issue_until is not None and (
            isinstance(self.seats, BoundPair)
            or any(
                not isinstance(t, datetime) or t.utcoffset() is None
                for t in (self.issue_until, self.read_until)
            )
            or not self.opens <= self.issue_until <= self.read_until
        ):
            raise ValueError("Invalid enrollment limits")
        if isinstance(self.seats, BoundPair):
            return
        for person, workspace, client in self.seats:
            if (
                str(UUID(person)) != person
                or str(UUID(workspace)) != workspace
                or client not in _CLIENT_IDS
            ):
                raise ValueError("Invalid workspace selection seat")

    def cutoff(self, *, issuing: bool) -> datetime | None:
        return self.issue_until if issuing else self.read_until

    def permits(self, person, workspace, client_id, *, created_at, now, issuing):
        cutoff = self.cutoff(issuing=issuing)
        return (
            (str(person), str(workspace), client_id) in self.seats
            and self.opens <= created_at <= now
            and (cutoff is None or now < cutoff)
        )
