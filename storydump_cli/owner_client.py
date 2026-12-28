"""Synthetic CLI client for one explicitly selected delegated connection.

There is no profile loader. Only an injected issuer, transport and OS keyring
can reach these paths. No legacy API URL, credential or browser session applies.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode

import click
import httpx

from src.services.target import vocabulary
from storydump_cli.commands import begin
from storydump_cli.commands.owner import owner_command
from storydump_cli.config import API_URL_ENV, DEFAULT_API_URL
from storydump_cli.output import Failure, emit
from storydump_cli.owner_catalog import SCOPES, TOOLS
from storydump_cli.storage import KeychainBackend

_REF = re.compile(TOOLS[0]["inputSchema"]["properties"]["workspace"]["pattern"])
_ALIAS = re.compile(r"(?!ws_)[a-z][a-z0-9_-]{0,31}")
_SECRET = re.compile(r"[A-Za-z0-9_-]{43}")
_WAIT_SECONDS = 180


def _denied(detail="Connection unavailable.", fix="Authorize a new alias in Settings."):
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


@dataclass(frozen=True)
class OwnerProfile:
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

    @property
    def binding(self):
        return {"client_id": self.client_id, "resource": self.origin + "/owner"}

    @property
    def scope(self):
        return " ".join(sorted(self.scopes))

    def code(self):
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
                        scope=self.scope,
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
                host = f"127.0.0.1:{listener.getsockname()[1]}"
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
        # A single transport invocation, with no redirects, proxies, shared
        # cookie jar, retries or logging of an authorization request.
        request = httpx.Request("POST", self.origin + path, **kwargs)
        response = self.transport.handle_request(request)
        try:
            if (
                response.is_redirect
                or response.headers.get("content-type", "").split(";")[0]
                != "application/json"
            ):
                raise ValueError
            raw = bytearray()
            for chunk in response.iter_bytes():
                if len(raw) + len(chunk) > 16384:
                    raise ValueError
                raw.extend(chunk)
            data = json.loads(raw, object_pairs_hook=_unique)
            if not isinstance(data, dict):
                raise ValueError
            return httpx.Response(response.status_code, json=data)
        finally:
            response.close()


def _check_pair(profile, pair):
    if not (
        pair.keys()
        == {
            "token_type",
            "scope",
            "workspace_ref",
            "access_token",
            "refresh_token",
            "expires_in",
        }
        and pair["token_type"] == "Bearer"
        and pair["scope"] == profile.scope
        and _REF.fullmatch(pair["workspace_ref"])
        and type(pair["expires_in"]) is int
        and 0 < pair["expires_in"] <= 900
        and pair["access_token"] != pair["refresh_token"]
        and all(
            _SECRET.fullmatch(pair[key])
            and not pair[key].startswith(vocabulary.TOKEN_PREFIX)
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
                "A synthetic client profile is required.",
            )
        self.directory = self.runtime.config_dir.resolve()
        self.service = (
            f"storydump.owner.v1:{self.profile.origin}:{self.profile.client_id}:"
            f"{self.profile.binding['resource']}:{self.directory}"
        )

    @contextmanager
    def locked(self):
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
                store = KeychainBackend("", self.profile.keyring)._resolve()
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
            raise _denied() from None

    def aliases(self):
        with self.locked() as (_, aliases):
            return aliases

    def exchange(self, store, params, *, aliases, ref=None):
        issued = int(self.runtime.now_fn().timestamp())
        response = self.profile.post(
            "/oauth/token", data={**self.profile.binding, **params}
        )
        if response.status_code != 200:
            raise _denied()
        pair = response.json()
        _check_pair(self.profile, pair)
        if ref is None and pair["workspace_ref"] in aliases.values():
            raise _denied()
        if ref is not None and (
            pair["workspace_ref"] != ref
            or pair["refresh_token"] == params["refresh_token"]
        ):
            raise _denied()
        store.set_password(
            self.service, pair["workspace_ref"], json.dumps([issued, pair])
        )
        return pair

    def connect(self, alias):
        if not _ALIAS.fullmatch(alias):
            raise click.UsageError("Invalid alias.")
        if alias in self.aliases():
            raise _denied("Alias already assigned.", "Choose a new alias.")
        try:
            params = self.profile.code()
        except Exception:
            raise _denied() from None
        with self.locked() as (store, aliases):
            if alias in aliases:
                raise _denied("Alias already assigned.", "Choose a new alias.")
            pair = self.exchange(store, params, aliases=aliases)
            ref = pair["workspace_ref"]
            aliases[alias] = ref
            store.set_password(self.service, "aliases", json.dumps(aliases))
            return ref

    def read(self, ref, payload):
        with self.locked() as (store, aliases):
            if ref not in aliases.values():
                raise _denied()
            issued, pair = json.loads(
                store.get_password(self.service, ref), object_pairs_hook=_unique
            )
            _check_pair(self.profile, pair)
            if pair["workspace_ref"] != ref or type(issued) is not int:
                raise _denied()
            if self.runtime.now_fn().timestamp() >= issued + pair["expires_in"] - 5:
                # Burn the local copy BEFORE sending. A lost answer or failed
                # replacement must never replay a single-use refresh token.
                store.set_password(self.service, ref, "null")
                pair = self.exchange(
                    store,
                    dict(
                        grant_type="refresh_token", refresh_token=pair["refresh_token"]
                    ),
                    aliases=aliases,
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

    @owner.command()
    @click.option(
        "--alias", multiple=True, required=True, help="New lowercase connection name."
    )
    @click.option(
        "--json",
        "json_mode",
        is_flag=True,
        help="Print the versioned response envelope.",
    )
    @click.pass_context
    def connect(ctx, alias, json_mode):
        """Authorize one read-only workspace in Settings. User only.

        \b
        Example
          storydump owner connect --alias studio
        """
        runtime = begin(ctx, "owner")
        runtime.json_mode |= json_mode
        if len(alias) != 1:
            raise click.UsageError("Select one alias.")
        ref = _Connections().connect(alias[0])
        emit(
            vocabulary.envelope(runtime.kind, {"workspace_ref": ref}),
            json_mode=runtime.json_mode,
        )
        return vocabulary.EXIT_OK

    return owner
