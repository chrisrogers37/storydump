"""One delegated workspace per alias.

The reviewed hosted profile fixes both endpoints and the public client.
Isolated profiles still require a synthetic origin, transport and keyring.
Neither uses legacy login, a user-supplied service URL or a cookie jar.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import aclosing, contextmanager
from dataclasses import dataclass, field
from threading import Thread
from urllib.parse import parse_qsl, urlencode

import click
import httpx

from src.services.target import vocabulary
from storydump_cli.commands import begin
from storydump_cli.commands.owner import owner_command
from storydump_cli.config import API_URL_ENV, DEFAULT_API_URL
from storydump_cli.output import TOKEN_PATTERN, Failure, emit
from storydump_cli.owner_catalog import (
    HISTORY_SCOPE,
    MEDIA_SCOPE,
    SETTINGS_SCOPE,
    INSPECTION_SCOPES,
    ALL_READ_SCOPES,
    INSIGHTS_SCOPE,
    CONTROLS_SCOPE,
    READINESS_SCOPES,
    SCOPES,
    TOOLS,
)
from storydump_cli.owner_profiles import (
    ACTION_SCOPES,
    add_profile_commands,
    permission_labels,
)
from storydump_cli.storage import resolve_os_keychain

_REF = re.compile(TOOLS[0]["inputSchema"]["properties"]["workspace"]["pattern"])
_ALIAS = re.compile(r"(?!ws_)[a-z][a-z0-9_-]{0,31}")
_SECRET = re.compile(r"[A-Za-z0-9_-]{43}")
_WAIT_SECONDS = 180
_HTTP_SECONDS = 10
_MAX_RESPONSE = 16384
_MAX_DISCOVERY = 128 * 1024
_MAX_PREVIEW = 3 * 1024 * 1024
_PLANNING = "planning"
_WITH_READINESS = "planning-and-readiness"
_INSPECTION_ACCESS = {
    "settings": SETTINGS_SCOPE,
    "history": HISTORY_SCOPE,
    "insights": INSIGHTS_SCOPE,
    "controls": CONTROLS_SCOPE,
    "all-reads": " ".join(sorted(ALL_READ_SCOPES)),
}


_CHANGE_SCOPES = {
    "settings": "settings:change",
    "reschedule": "stories:reschedule",
    "moderate": "stories:moderate",
    "mix": "mix:change",
    "rename": "workspace:rename",
    "team": "team:manage",
    "destinations": "destinations:create",
    "insights": INSIGHTS_SCOPE,
    "controls": CONTROLS_SCOPE,
    "sources": "sources:change",
    "library": "library:change",
    "plan": "stories:plan",
    "publishing": "publishing:control",
    "publish": "stories:publish",
    "review-media": "stories:review-media",
}


def _management_scope(allowed, confirm_in):
    if not any(_CHANGE_SCOPES.get(name) in ACTION_SCOPES for name in allowed):
        return None
    if "review-media" in allowed and "publish" not in allowed:
        return None
    scopes = INSPECTION_SCOPES | {
        "changes:review",
        *(_CHANGE_SCOPES[key] for key in allowed),
    }
    if confirm_in == "chat":
        scopes |= {"changes:confirm"}
    return " ".join(sorted(scopes))


def _with_media(scope):
    return " ".join(sorted([*scope.split(), MEDIA_SCOPE]))


def _known_scope(profile, scope):
    """Rebuild this one request. Reject unknown, duplicate or reordered scopes."""
    if not isinstance(scope, str):
        return False
    parts = set(scope.split())
    if scope != " ".join(sorted(parts)):
        return False
    if MEDIA_SCOPE in parts:
        if HISTORY_SCOPE not in parts:
            return False
        parts.remove(MEDIA_SCOPE)
    base = " ".join(sorted(parts))
    if base in profile.access_options.values():
        return True
    if not isinstance(profile, HostedOwnerProfile):
        return False
    # A stored nine-read profile stays on its original permission set.
    if parts == INSPECTION_SCOPES:
        return True
    changes = {name for name, value in _CHANGE_SCOPES.items() if value in parts}
    mode = "chat" if "changes:confirm" in parts else "browser"
    return base == _management_scope(changes, mode)


def _safe_alias(alias):
    return _ALIAS.fullmatch(alias) and not TOKEN_PATTERN.search(alias)


def _issuer_unavailable(*, uncertain: bool) -> Failure:
    return Failure(
        code=vocabulary.EXIT_API_UNREACHABLE,
        reason="api_unreachable",
        detail="Connection exchange unconfirmed."
        if uncertain
        else "Authorization service unavailable.",
        fix="Review connections in Settings and reconnect with a new alias. Do not repeat the exchange.",
    )


def _denied(
    detail="Connection unavailable.",
    fix="Review your connections in Settings and reconnect with a new alias.",
):
    return Failure(
        code=vocabulary.EXIT_NOT_AUTHORIZED,
        reason="not_authorized",
        detail=detail,
        fix=fix,
    )


def _unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError
    return values


def _callback(redirect, uri, issuer, state):
    if not redirect.startswith(uri + "?") or "#" in redirect or len(redirect) > 4096:
        raise ValueError
    fields = _unique(
        parse_qsl(
            redirect.partition("?")[2],
            strict_parsing=True,
            keep_blank_values=True,
            max_num_fields=3,
        )
    )
    if (
        fields.keys() != {"code", "iss", "state"}
        or fields["iss"] != issuer
        or not hmac.compare_digest(fields["state"], state)
        or not _SECRET.fullmatch(fields["code"])
    ):
        raise ValueError
    return fields["code"]


def _receive(listener, host):
    """Accept one bounded GET without logging or echoing its request target."""
    deadline = time.monotonic() + _WAIT_SECONDS
    listener.settimeout(_WAIT_SECONDS)
    conn, _ = listener.accept()
    with conn:
        raw = bytearray()
        while b"\r\n\r\n" not in raw:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or len(raw) >= 8192:
                raise TimeoutError
            conn.settimeout(remaining)
            chunk = conn.recv(8192 - len(raw))
            if not chunk:
                raise ValueError
            raw.extend(chunk)
        first, *headers = raw.decode("ascii").split("\r\n")
        method, target, version = first.split(" ")
        hosts = [
            h.partition(":")[2].strip()
            for h in headers
            if h.lower().startswith("host:")
        ]
        if method != "GET" or version != "HTTP/1.1" or hosts != [host]:
            raise ValueError
        conn.sendall(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nCache-Control: no-store\r\n"
            b"Referrer-Policy: no-referrer\r\nConnection: close\r\n\r\nReturn to the CLI."
        )
        return "http://" + host + target


class _RequestLoop(asyncio.SelectorEventLoop):
    async def getaddrinfo(self, host, port, **options):
        # asyncio.run joins its executor on shutdown. A blocked system lookup
        # must not extend the deadline or keep the alias lock. Only DNS runs
        # off-loop. Cancellation discards late results before any connection.
        lookup = Future()

        def resolve():
            if not lookup.set_running_or_notify_cancel():
                return
            try:
                lookup.set_result(socket.getaddrinfo(host, port, **options))
            except Exception as exc:
                lookup.set_exception(exc)

        Thread(target=resolve, daemon=True).start()
        return await asyncio.wrap_future(lookup)


class _OwnerClient:
    """Shared PKCE handoff and bounded wire protocol."""

    @property
    def binding(self):
        return {"client_id": self.client_id, "resource": self.origin + "/owner"}

    @property
    def scope(self):
        return " ".join(sorted(self.scopes))

    @property
    def access_options(self):
        # Synthetic profiles may intentionally request less than planning.
        options = {_PLANNING: self.scope}
        if self.scopes == SCOPES:
            options[_WITH_READINESS] = " ".join(sorted(READINESS_SCOPES))
        return options

    def code(self, scope):
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        digest = hashlib.sha256(verifier.encode()).digest()

        def url(uri):
            return (
                self.origin
                + "/oauth/authorize?"
                + urlencode(
                    dict(
                        self.binding,
                        response_type="code",
                        scope=scope,
                        state=state,
                        redirect_uri=uri,
                        code_challenge_method="S256",
                        code_challenge=base64.urlsafe_b64encode(digest)
                        .decode()
                        .rstrip("="),
                    )
                )
            )

        if self.authorize is not None:
            uri = "http://127.0.0.1:49152/callback"
            redirect = self.authorize(url(uri))
        elif self.open_browser is not None:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen(1)
                port = listener.getsockname()[1]
                if not 1024 <= port <= 65535:
                    raise ValueError
                host = f"127.0.0.1:{port}"
                uri = "http://" + host + "/callback"
                if not self.open_browser(url(uri)):
                    raise ValueError
                redirect = _receive(listener, host)
        else:
            raise ValueError
        return dict(
            grant_type="authorization_code",
            code=_callback(redirect, uri, self.origin, state),
            code_verifier=verifier,
            redirect_uri=uri,
        )

    def post(self, path, **kwargs):
        # Call the transport directly so no client can follow a redirect,
        # persist a cookie, retry a credential or log an authorization URL.
        if path not in ("/oauth/token", "/owner"):
            raise ValueError
        return asyncio.run(self._post(path, **kwargs), loop_factory=_RequestLoop)

    async def _post(self, path, **kwargs):
        # A read timeout limits inactivity. One deadline must also cancel a
        # request that keeps making progress without finishing its headers.
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _HTTP_SECONDS
        async with asyncio.timeout_at(deadline):
            result = await self._send(path, deadline, **kwargs)
        # A ready callback can win the race with timeout delivery.
        if loop.time() >= deadline:
            raise httpx.ReadTimeout("Response deadline elapsed.")
        return result

    async def _send(self, path, deadline, **kwargs):
        limit = _MAX_RESPONSE
        if path == "/owner":
            limit = {
                "tools/list": _MAX_DISCOVERY,
                "story_preview": _MAX_PREVIEW,
                "review_image": _MAX_PREVIEW,
            }.get(kwargs["json"]["name"], _MAX_RESPONSE)
        request = httpx.Request(
            "POST",
            self.origin + path,
            extensions={"timeout": httpx.Timeout(_HTTP_SECONDS).as_dict()},
            **kwargs,
        )
        request.headers["Accept-Encoding"] = "identity"
        async with (
            self.transport as transport,
            aclosing(await transport.handle_async_request(request)) as response,
        ):
            # A gateway failure does not establish whether the issuer
            # committed. Only a bounded, explicit issuer refusal can do that.
            if path == "/oauth/token" and response.status_code not in (
                200,
                400,
                401,
                403,
                503,
            ):
                raise _issuer_unavailable(uncertain=True)
            if (
                response.is_redirect
                or response.headers.get("content-encoding", "identity") != "identity"
                or response.headers.get("content-type", "").split(";")[0]
                != "application/json"
            ):
                raise ValueError
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                if asyncio.get_running_loop().time() >= deadline:
                    raise httpx.ReadTimeout("Response deadline elapsed.")
                if len(raw) + len(chunk) > limit:
                    raise ValueError
                raw.extend(chunk)
            data = json.loads(raw, object_pairs_hook=_unique)
            if not isinstance(data, dict):
                raise ValueError
            return httpx.Response(response.status_code, json=data)


@dataclass(frozen=True)
class OwnerProfile(_OwnerClient):
    origin: str
    client_id: str
    scopes: frozenset[str]
    transport: httpx.MockTransport = field(kw_only=True, repr=False)
    keyring: object = field(kw_only=True, repr=False)
    # Fixtures can return the full callback URI in-process without opening a port.
    authorize: Callable[[str], str] | None = field(
        default=None, kw_only=True, repr=False
    )
    open_browser: Callable[[str], bool] | None = field(
        default=None, kw_only=True, repr=False
    )

    def __post_init__(self):
        if not (
            re.fullmatch(r"https://(?:[a-z0-9-]+\.)+invalid", self.origin)
            and re.fullmatch(r"[A-Za-z0-9._-]{1,128}", self.client_id)
            and isinstance(self.scopes, frozenset)
            and self.scopes
            and self.scopes <= SCOPES
            and isinstance(self.transport, httpx.MockTransport)
            and self.keyring is not None
        ):
            raise ValueError("Invalid synthetic CLI profile")


def _open_browser(url: str) -> bool:
    """Use only a native desktop opener. No shell, BROWSER or terminal fallback."""
    if sys.platform == "darwin":
        command = ["/usr/bin/open"]
    elif sys.platform == "linux":
        command = ["/usr/bin/gio", "open"]
    else:
        return False
    desktop = (
        "HOME",
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
    )
    result = subprocess.run(
        [*command, url],
        env={name: os.environ[name] for name in desktop if name in os.environ},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=_HTTP_SECONDS,
    )
    return result.returncode == 0


@dataclass(frozen=True)
class HostedOwnerProfile(_OwnerClient):
    """No constructor arguments. The OS store is resolved lazily before consent."""

    origin = vocabulary.API_URL
    client_id = vocabulary.OWNER_CLI_CLIENT_ID
    scopes = SCOPES
    keyring = None
    authorize = None

    @property
    def access_options(self):
        return {**super().access_options, **_INSPECTION_ACCESS}

    def open_browser(self, url):
        return _open_browser(url)

    @property
    def transport(self):
        return httpx.AsyncHTTPTransport(verify=True, trust_env=False, retries=0)


def installed_owner_profile() -> HostedOwnerProfile:
    return HostedOwnerProfile()


def _check_pair(pair):
    if not (
        isinstance(pair, dict)
        and pair.keys()
        == {
            "token_type",
            "scope",
            "workspace_ref",
            "access_token",
            "refresh_token",
            "expires_in",
        }
        and pair["token_type"] == "Bearer"
        and _REF.fullmatch(pair["workspace_ref"])
        and type(pair["expires_in"]) is int
        and 0 < pair["expires_in"] <= 900
        and pair["access_token"] != pair["refresh_token"]
        and all(
            _SECRET.fullmatch(pair[key])
            and not pair[key].startswith(vocabulary.TOKEN_PREFIX)
            and pair[key] not in pair["workspace_ref"]
            for key in ("access_token", "refresh_token")
        )
    ):
        raise ValueError


class _Connections:
    def __init__(self):
        ctx = click.get_current_context()
        self.runtime = ctx.obj
        self.profile = self.runtime.owner_profile
        if (
            self.runtime.api_url != DEFAULT_API_URL
            or self.runtime.env.get(API_URL_ENV)
            or ctx.find_root().get_parameter_source("api_url")
            == click.core.ParameterSource.COMMANDLINE
        ):
            raise click.UsageError("Owner connections cannot use host overrides.")
        if self.profile is None:
            raise _denied(
                "Owner connections are disabled.",
                "This release has no workspace read connection.",
            )
        self.directory = self.runtime.config_dir.resolve()
        self.service = (
            f"storydump.owner.v1:{self.profile.origin}:{self.profile.client_id}:"
            f"{self.profile.binding['resource']}:{self.directory}"
        )

    @contextmanager
    def locked(self, *, local=False):
        """Serialize the keychain namespace across processes, including rotation.

        Lock the directory itself. No credential or lock file is ever written.
        Unsupported platforms and unavailable OS keychains fail closed.
        """
        try:
            import fcntl

            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                store = resolve_os_keychain(self.profile.keyring)
                raw = store.get_password(self.service, "aliases")
                aliases = (
                    {} if raw is None else json.loads(raw, object_pairs_hook=_unique)
                )
                if len(set(aliases.values())) != len(aliases) or not all(
                    _ALIAS.fullmatch(a) and _REF.fullmatch(r)
                    for a, r in aliases.items()
                ):
                    raise ValueError
                yield store, aliases
            finally:
                os.close(fd)
        except Failure:
            raise
        except Exception:
            # Provider, browser and keychain exceptions can contain credentials.
            if local:
                raise Failure(
                    code=vocabulary.EXIT_REFUSED,
                    reason="storage_unavailable",
                    detail="Could not verify the local profiles. Remote access is unchanged.",
                    fix="Check your OS keychain and run storydump owner profiles again.",
                ) from None
            raise _denied() from None

    def aliases(self):
        with self.locked() as (_, aliases):
            return aliases

    def _stored(self, raw, ref):
        """Validate the same binding and refresh deadline for offline and live use."""
        issued, pair = json.loads(raw, object_pairs_hook=_unique)
        _check_pair(pair)
        # A damaged issue time cannot establish either access freshness
        # or that a single-use refresh should be spent.
        now = self.runtime.now_fn().timestamp()
        if (
            pair["workspace_ref"] != ref
            or not _known_scope(self.profile, pair["scope"])
            or type(issued) is not int
            or not 0 < issued <= now
        ):
            raise ValueError
        return pair, now >= issued + pair["expires_in"] - 5

    def profiles(self):
        rows = []
        with self.locked(local=True) as (store, aliases):
            for alias, ref in sorted(aliases.items()):
                if not _safe_alias(alias):
                    raise ValueError
                raw = store.get_password(self.service, ref)
                try:
                    pair, due = self._stored(raw, ref)
                except (TypeError, ValueError):
                    # Missing, damaged or spent. Keep other aliases visible.
                    status, permissions = "unavailable", []
                else:
                    status = "refresh_due" if due else "stored"
                    permissions = permission_labels(pair["scope"])
                rows.append(dict(alias=alias, status=status, permissions=permissions))
        return rows

    def forget(self, alias):
        if not _safe_alias(alias):
            raise click.UsageError("Invalid alias.")
        with self.locked(local=True) as (store, aliases):
            if alias not in aliases:
                raise Failure(
                    code=vocabulary.EXIT_NOT_FOUND,
                    reason="not_found",
                    detail="Local alias not found.",
                    fix="Check the exact name with storydump owner profiles.",
                )
            # Delete first. If saving the index fails, the remaining alias
            # is unavailable and can still be removed without a credential.
            ref = aliases.pop(alias)
            if store.get_password(self.service, ref) is not None:
                store.delete_password(self.service, ref)
                if store.get_password(self.service, ref) is not None:
                    raise ValueError
            self._save(store, "aliases", aliases)

    def _save(self, store, key, value):
        encoded = json.dumps(value)
        store.set_password(self.service, key, encoded)
        if store.get_password(self.service, key) != encoded:
            raise ValueError

    def exchange(self, store, params, *, aliases, scope, ref=None):
        issued = int(self.runtime.now_fn().timestamp())
        try:
            response = self.profile.post(
                "/oauth/token", data={**self.profile.binding, **params}
            )
            pair = response.json()
            if response.status_code != 200:
                if pair.keys() != {"error"}:
                    raise ValueError
                reason = pair["error"]
                if (
                    response.status_code in (400, 503)
                    and reason == "temporarily_unavailable"
                ):
                    raise _issuer_unavailable(uncertain=False)
                if response.status_code in (400, 401, 403) and reason in (
                    "invalid_grant",
                    "invalid_client",
                    "unauthorized_client",
                    "invalid_request",
                    "invalid_scope",
                    "invalid_target",
                    "unsupported_grant_type",
                    "access_denied",
                ):
                    raise _denied()
                raise ValueError
            _check_pair(pair)
            if pair["scope"] != scope:
                raise ValueError
            if ref is None and pair["workspace_ref"] in aliases.values():
                raise ValueError
            if ref is not None and (
                pair["workspace_ref"] != ref
                or pair["refresh_token"] == params["refresh_token"]
            ):
                raise ValueError
        except Failure:
            raise
        except Exception:
            # The issuer may already have consumed the credential. A broken
            # reply does not establish a refusal or permit another attempt.
            raise _issuer_unavailable(uncertain=True) from None
        self._save(store, pair["workspace_ref"], [issued, pair])
        return pair

    def connect(self, alias, access, allowed=(), confirm_in=()):
        if not _safe_alias(alias):
            raise click.UsageError("Invalid alias.")
        if len(set(allowed)) != len(allowed):
            raise click.UsageError("Choose each requested permission once.")
        media = "media" in allowed
        changes = set(allowed) - {"media"}
        scope = self.profile.access_options.get(access)
        if access == "manage" and isinstance(self.profile, HostedOwnerProfile):
            if len(confirm_in) > 1:
                raise click.UsageError("Choose one confirmation method.")
            scope = _management_scope(
                changes, confirm_in[0] if confirm_in else "browser"
            )
            if scope is None:
                raise click.UsageError("Choose valid management permissions.")
        elif changes or confirm_in:
            raise click.UsageError("Permissions require a new management connection.")
        if scope is None:
            raise _denied()
        if media:
            if HISTORY_SCOPE not in scope.split():
                raise click.UsageError("Media previews require Story history.")
            scope = _with_media(scope)
        with self.locked() as (store, aliases):
            if alias in aliases:
                raise _denied("Alias already assigned.", "Choose a new alias.")
            # An OS store may allow reads while refusing writes. Exercise the
            # unchanged index before asking a member to approve anything.
            if isinstance(self.profile, HostedOwnerProfile):
                self._save(store, "aliases", aliases)
        try:
            params = self.profile.code(scope)
        except Exception:
            raise _denied() from None
        with self.locked() as (store, aliases):
            if alias in aliases:
                raise _denied("Alias already assigned.", "Choose a new alias.")
            pair = self.exchange(store, params, aliases=aliases, scope=scope)
            ref = pair["workspace_ref"]
            aliases[alias] = ref
            self._save(store, "aliases", aliases)
            return ref

    def read(self, ref, payload):
        with self.locked() as (store, aliases):
            if ref not in aliases.values():
                raise _denied()
            pair, due = self._stored(store.get_password(self.service, ref), ref)
            scopes = set(pair["scope"].split())
            if (
                payload["name"] in {"team_status", "preview_team"}
                and "team:manage" not in scopes
            ):
                raise _denied(
                    "This connection cannot manage Team access.",
                    "Use a connection approved with --access manage --allow team.",
                )
            if (
                payload["name"] == "story_preview"
                and not {HISTORY_SCOPE, MEDIA_SCOPE} <= scopes
            ):
                raise _denied(
                    "This connection cannot retrieve Story previews.",
                    "Open the review link in a signed-in browser instead.",
                )
            if (
                payload["name"] == "review_image"
                and not {"stories:publish", "stories:review-media"} <= scopes
            ):
                raise _denied(
                    "This connection cannot retrieve proposed photos.",
                    "Review the pending request in Settings instead.",
                )
            if due:
                # Burn the local copy BEFORE sending. A lost answer or failed
                # replacement must never replay a single-use refresh token.
                self._save(store, ref, None)
                pair = self.exchange(
                    store,
                    dict(
                        grant_type="refresh_token", refresh_token=pair["refresh_token"]
                    ),
                    aliases=aliases,
                    scope=pair["scope"],
                    ref=ref,
                )
        try:
            response = self.profile.post(
                "/owner",
                json=payload,
                headers={"Authorization": "Bearer " + pair["access_token"]},
            )
            if any(
                pair[key] in response.text for key in ("access_token", "refresh_token")
            ):
                raise ValueError
            return response
        except Exception:
            raise ValueError from None


def installed_owner() -> click.Group:
    owner = owner_command(
        TOOLS,
        lambda: _Connections().aliases(),
        lambda ref, payload: _Connections().read(ref, payload),
    )
    add_profile_commands(owner, _Connections)

    @owner.command()
    @click.option(
        "--alias", multiple=True, required=True, help="New lowercase connection name."
    )
    @click.option(
        "--access",
        type=click.Choice([_PLANNING, _WITH_READINESS, *_INSPECTION_ACCESS, "manage"]),
        multiple=True,
        default=(_PLANNING,),
        show_default=True,
        help="Choose a read set or manage for nine summary reads and reviewed changes.",
    )
    @click.option(
        "--allow",
        "allowed",
        multiple=True,
        type=click.Choice([*_CHANGE_SCOPES, "media"]),
        help="With history, all-reads or manage, add media for posted previews. With manage, choose settings, reschedule, moderate, plan, library, sources, rename, team, destinations, mix or publish. Add insights for forecasts, content supply and activity or controls for private Settings steps. Mix and Instagram past-post policy changes need publishing. Repeat --allow to combine permissions. Add review-media to see proposed photos with publish. Add publishing to allow changes that can start automatic posting.",
    )
    @click.option(
        "--confirm-in",
        multiple=True,
        type=click.Choice(["browser", "chat"]),
        help="With manage, require a decision in Settings (default) or trust this client to relay each explicit decision.",
    )
    @click.option(
        "--json",
        "json_mode",
        is_flag=True,
        help="Print the versioned response envelope.",
    )
    @click.pass_context
    def connect(ctx, alias, access, allowed, confirm_in, json_mode):
        """Authorize one workspace in Settings. User only.

        Only workspace owners can approve readiness, settings, history, insights or controls. Insights include account handles.
        Choose a new alias for separate approval. Existing connections keep
        their permissions. History returns browser links without media or
        captions. Use --allow media to enable a separate preview request.

        Use --allow destinations for a handle without login. Starting a
        schedule also requires --allow publishing.

        Use --allow team to check one email address, invite a Member,
        withdraw an invitation or remove a Member after exact review.
        Email addresses may remain in shell history, chat and reviews.
        Role elevation, ownership and credentials stay private.

        Use --allow publish to propose an individual Story. Confirm in
        Settings by default. To confirm photos through a trusted client,
        include --allow review-media and --confirm-in chat. The client may
        keep a copy. Review the exact image before each explicit decision.

        \b
        Examples
          storydump owner connect --alias studio
          storydump owner connect --alias studio-ready --access planning-and-readiness
          storydump owner connect --alias studio-all --access all-reads
          storydump owner connect --alias studio-media --access history --allow media
          storydump owner connect --alias studio-manage --access manage --allow settings
          storydump owner connect --alias studio-review --access manage --allow moderate
          storydump owner connect --alias studio-plan --access manage --allow plan
          storydump owner connect --alias studio-team --access manage --allow team
          storydump owner connect --alias studio-post --access manage --allow publish
        """
        runtime = begin(ctx, "owner")
        runtime.json_mode |= json_mode
        if len(alias) != 1:
            raise click.UsageError("Select one alias.")
        if len(access) != 1:
            raise click.UsageError("Select one access level.")
        ref = _Connections().connect(alias[0], access[0], allowed, confirm_in)
        emit(
            vocabulary.envelope(runtime.kind, {"workspace_ref": ref}),
            json_mode=runtime.json_mode,
        )
        return vocabulary.EXIT_OK

    return owner
