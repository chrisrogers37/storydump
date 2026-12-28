"""Sign-in, hosted on the API, and
the Drive connect leg's callback — the same shape with a different purpose.

`GET /auth/google` mints an anonymous `oauth_states` row and sends the browser
to Google; `GET /auth/google/callback` consumes that state one-shot, exchanges
the code server-side, verifies the ID token, upserts the identity keyed on the
subject, mints the opaque session and sets the cookie; `POST /auth/signout`
revokes it (``?everywhere=true``: every live session and API token of that user). One
verifier, one credential, and no secret anywhere that could mint a session
for an arbitrary user — the reason this lives here and not on the front end.

`POST /auth/google/claim` is the same start for a waitlist admission's claim
link (signup admission functions): the site's claim page form-posts the link's token,
and the token waits in the `__Host-sd_claim` cookie for the callback, so it is never
in a URL the API receives. At the callback, a new account the sign-up gate
refuses spends the claim, in one savepoint with the user it creates; any other
sign-in does not ask it, and every answer deletes the cookie. An account
created at the admission's own address still uses the admission up, its link
with it, in the database (`trg_signup_admission_consume`).

Two transactions bracket the provider call, never one around it:
the state is consumed and COMMITTED before Google is contacted, so a failed
exchange costs the person a fresh click and nothing else, and the write opens
afterwards. The pre-auth endpoints (both starts and the callback) debit the
durable `preauth_ip` counter (30/min per client IP) in the same
transaction as the state work, so a refused request leaves no debit behind.
That first transaction is `_consume_callback`, written once for every callback.

`GET /auth/google-drive/callback` is the other half of
`POST /api/v1/workspaces/{ws}/sources/{id}/connect`.
The state was minted for a signed-in admin and pins the workspace and the
user. A state minted for another leg is refused by name at consume; the
returning browser must carry the session of the state's user, and that user
must still hold the floor of the command the state's purpose stands for
(`commands.connect_floor`), checked again inside the write; the credential is
written inside a unit of work for THAT workspace as THAT user, so the audit
trigger names the actor and `p_tenant` binds the row. Both legs' redirect URIs come from `google_client`.
The state row also carries the PKCE verifier (RFC 7636) that the
exchange sends with the code.

Failures redirect to the front end's `/auth/error` with a closed ``reason``
(the front end already renders it) when `WEB_APP_URL` is set, and answer JSON
400 otherwise. Reasons: ``denied`` (the person or Google declined) ·
``missing_params`` · ``state_refused`` (unknown, expired, consumed, minted
for another leg, the nonce cookie did not match, or — Drive — the state
carries no PKCE verifier the ring can read) · ``exchange_failed`` ·
``identity_collision`` (sign-in: the verified email belongs to another
account — never merged) · ``not_admitted`` (sign-in: a new account whose
email nobody admitted or invited, `fn_signup_admitted`) · ``claim_refused`` (sign-in: such an
account's claim link was used, replaced or unknown, or its spot is taken, signup admission functions;
or the claim page posted no token of a claim's shape) — those two land on
`/login?error=…`, beside the waitlist, rather than on this page ·
``grant_incomplete`` (Drive: Google answered
with a grant the leg will not keep; `google_drive_oauth.REDIRECT_REASON` maps
each refusal) · ``workspace_closing`` (the workspace is no longer active)
· ``permissions_unconfirmed`` (Instagram could not confirm both
requested permissions) · ``already_connected`` (Instagram: the real account is already
another destination in this workspace) · ``history_setup_failed`` (Instagram,
where the past-posts source is live: the history choice could not be applied, and
nothing the callback wrote landed). A Drive failure also carries
``flow=drive`` and an Instagram one ``flow=instagram``: the page is
sign-in-shaped by default and needs to know which leg it renders for.

`GET /auth/instagram-login/callback` is the other half of
`POST /api/v1/workspaces/{ws}/accounts/{id}/connect`: the same
shape as the Drive leg, using the web-origin callback registered in the Meta app. The admin check runs again at the callback,
inside the write transaction. Every connection records the verified Meta identity
of the exchange (`identity_mappings`). Missing identity proof refuses the whole
landing as ``exchange_failed``. A live past-posts source also applies the history
choice and returns the applied result's id (`connect_choice`).
"""

from __future__ import annotations

import re
import uuid
from typing import Optional
from urllib.parse import parse_qsl, urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from src.api import google_client, instagram_client
from src.api import principal as principal_mod
from src.api.principal import (
    bounded_body,
    clear_session_cookie,
    preauth_guard,
    presented_token,
    require_engine,
    require_same_origin,
    set_session_cookie,
)
from src.config.settings import settings
from src.exceptions.base import StorydumpError
from src.exceptions.tenancy import TenantResolutionError
from src.services.target import (
    commands,
    connect_choice,
    google_drive_oauth,
    google_oidc,
    identity,
    identity_mappings,
    ig_login_oauth,
    media_sync,
    owner_connections,
    provisioning,
    sessions,
    signin_mailbox,
    signup_admissions,
    source_state,
    tenant_resolution,
)
from src.services.target.instagram_sources import (
    PastPostsAuthorization,
    PastPostsRefused,
)
from src.services.target.oauth_states import (
    STATE_TTL_SECONDS,
    OAuthStateRefused,
    code_verifier_of,
    connect_state_current,
    consume_state,
    issue_state,
    new_state,
)
from src.services.target.unit_of_work import unit_of_work
from src.services.target.webhook_ingress import verify_secret_token
from src.utils.datetime_utils import utcnow
from src.utils.logger import logger

router = APIRouter(tags=["auth"])

#: The CSRF double-submit cookie for the anonymous sign-in state.
#: Lax lets a top-level navigation back from Google carry it. The relay
#: forwards this host-only cookie exclusively to the sign-in callback.
NONCE_COOKIE = "__Host-sd_oauth_nonce"

#: A claim link's token on its way to the sign-in callback (signup admission functions),
#: set by `POST /auth/google/claim` with the nonce's path and lifetime.
#: A cookie and never a query string, so the token rests in no access log the
#: API writes.
CLAIM_COOKIE = "__Host-sd_claim"
#: The pending mailbox-code challenge, held by the browser that started
#: signing in.
MAILBOX_COOKIE = "__Host-sd_mailbox"
#: The front end's note that this browser is on its way to an invitation.
INVITE_MARKER_COOKIE = "__Host-storydump_invite"

#: The browser relay submits a small URL-encoded form. Bound bytes before decoding.
CLAIM_MAX_BODY_BYTES = 4096
CLAIM_MAX_FIELDS = 4
CLAIM_MAX_VALUE_BYTES = 1024
MAILBOX_MAX_BODY_BYTES = 64

#: Where a finished sign-in lands by default.
SIGNIN_LANDING = "/welcome"
#: Where `GET /auth/google?to=api-tokens` lands: one fixed word, never an
#: address, carried through Google in the nonce cookie as ``verify`` is. Any
#: other word, and a sign-in that still owes a mailbox proof, lands on
#: `SIGNIN_LANDING`.
API_TOKENS_LANDING = "/dashboard/settings?tab=tokens"

#: The pre-auth guard's 429 (`principal.preauth_guard`).
SIGNIN_LIMITED = "too many sign-in attempts"

#: The Drive leg's name on the error page (`flow=`); sign-in carries none.
DRIVE_FLOW = "drive"
#: The Instagram connect leg's.
INSTAGRAM_FLOW = "instagram"


def _refuse(path: str, key: str, reason: str, **extra: str) -> Response:
    """A refusal on the front end's *path* as `?<key>=<reason>` — or, without
    a front end, JSON 400 with the reason as `detail`."""
    origin = settings.web_app_origin
    if origin:
        query = urlencode({key: reason, **extra})
        return RedirectResponse(f"{origin}{path}?{query}", status_code=302)
    return JSONResponse(status_code=400, content={"detail": reason, **extra})


#: RFC 6749 §4.1.2.1's closed list of authorization error codes. A callback's
#: ``error`` arrives in the query string, which the access log no longer
#: prints, so `_consume_callback` logs it: as one of these, or as ``other``,
#: because any other value is the caller's own text.
OAUTH_ERRORS = frozenset(
    {
        "access_denied",
        "invalid_request",
        "invalid_scope",
        "server_error",
        "temporarily_unavailable",
        "unauthorized_client",
        "unsupported_response_type",
    }
)


def _fail(reason: str, *, flow: Optional[str] = None) -> Response:
    """The error page — or JSON 400 without a front end — with the leg named
    when it is not sign-in's."""
    return _refuse("/auth/error", "reason", reason, **({"flow": flow} if flow else {}))


def _landing(path: str = SIGNIN_LANDING) -> str:
    """Where a finished leg lands on the front end: sign-in on `/welcome`, the
    Drive connect on the settings screen the button that started it lives on.
    `/` without a front end."""
    origin = settings.web_app_origin
    return f"{origin}{path}" if origin else "/"


def _signin_visitor(request: Request) -> str | None:
    """Attribute a relayed visitor only after authenticating the sending site."""
    client = None
    secret = (settings.AUTH_RELAY_SECRET or "").strip()
    authenticated = bool(secret) and verify_secret_token(
        request.headers.get("x-auth-relay-secret"), secret
    )
    if authenticated:
        client = principal_mod.address_key(request.headers.get("x-auth-visitor-ip"))
    if request.app.state.is_production:
        if not secret:
            raise HTTPException(503, "sign-in relay is not configured")
        if not authenticated:
            raise HTTPException(403, "sign-in requires the configured relay")
        if client is None:
            raise HTTPException(503, "sign-in relay requires a visitor address")
    return client


async def _signin_guard(conn, request: Request) -> None:
    await preauth_guard(
        conn, request, detail=SIGNIN_LIMITED, client=_signin_visitor(request)
    )


async def _consume_callback(
    request: Request,
    *,
    state: Optional[str],
    code: Optional[str],
    error: Optional[str],
    expected_provider: str,
    expected_purpose,
    cookie_nonce: Optional[str] = None,
    flow: Optional[str] = None,
    require_presenter: bool = False,
) -> dict | Response:
    """The callback preamble every leg shares: the provider's own error, the
    two required params, then the first transaction — the pre-auth debit and
    the one-shot consume, refusing BY NAME a state minted for another leg.
    Returns the consumed state row, or the failure response to send as-is.

    *require_presenter* is the connect legs' rule: **the state row is
    necessary and not sufficient.** It pins the user who started the flow, and
    the returning browser must carry the session cookie the API set at sign-in
    (it rides the top-level return navigation under SameSite=Lax), resolving
    to that same user — refused before the code is spent. The row returned
    then carries that session's id as ``presenter_session_id``: an applied
    connection result is bound to it."""
    engine = require_engine(request)
    label = {DRIVE_FLOW: "drive connect", INSTAGRAM_FLOW: "instagram connect"}.get(
        flow, "google sign-in"
    )
    # The access log prints no query string (`src/utils/logger.py`), so these
    # two exits name themselves. Neither prints the provider's own text.
    if error:
        said = error if error in OAUTH_ERRORS else "other"
        logger.info(
            "%s: the provider returned error=%s; nothing was consumed", label, said
        )
        return _fail("denied", flow=flow)
    if not state or not code:
        logger.info("%s: the callback carried no state or no code", label)
        return _fail("missing_params", flow=flow)
    async with engine.begin() as conn:
        await _signin_guard(conn, request)
        try:
            row = await consume_state(
                conn,
                state=state,
                cookie_nonce=cookie_nonce,
                expected_provider=expected_provider,
                expected_purpose=expected_purpose,
            )
        except OAuthStateRefused as exc:
            logger.warning("%s: state refused: %s", label, exc)
            return _fail("state_refused", flow=flow)
    if require_presenter:
        presenter = await _presenting_session(request)
        if presenter is None or str(presenter.user_id) != str(row["user_id"]):
            logger.warning(
                "%s: the returning browser's session is not the state's user"
                " (presented=%s)",
                label,
                "none" if presenter is None else "other",
            )
            return _fail("state_refused", flow=flow)
        row["presenter_session_id"] = str(presenter.id)
    return row


def _set_signin_cookie(
    response: Response, name: str, value: str, *, max_age: int = STATE_TTL_SECONDS
) -> None:
    """A host-prefixed sign-in credential with the one-shot state's lifetime."""
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )


def _clear_signin_cookie(response: Response, name: str) -> None:
    """Expire a sign-in credential with the same host-only attributes."""
    response.delete_cookie(
        name,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )


async def _start_signin(
    request: Request,
    *,
    status_code: int,
    verify: str | None,
    visitor: str | None,
    to: str | None = None,
) -> Response:
    """The start both sign-in routes share: the pre-auth debit and an
    anonymous `signin` state in one transaction, then the redirect to Google
    with the state, sent as *status_code*, carrying the CSRF cookie the
    callback demands."""
    client_id, _, redirect_uri = google_client.configured(
        google_client.SIGNIN_CALLBACK_PATH
    )
    engine = require_engine(request)
    cookie_nonce = new_state()
    if verify == "mailbox":
        cookie_nonce = "verify-" + cookie_nonce
    elif to == "api-tokens":
        cookie_nonce = "api-tokens-" + cookie_nonce
    async with engine.begin() as conn:
        await preauth_guard(conn, request, detail=SIGNIN_LIMITED, client=visitor)
        state = await issue_state(
            conn,
            purpose="signin",
            provider=identity.PROVIDER_GOOGLE,
            cookie_nonce=cookie_nonce,
        )
    response = RedirectResponse(
        google_oidc.authorization_url(
            client_id=client_id, redirect_uri=redirect_uri, state=state
        ),
        status_code=status_code,
    )
    _set_signin_cookie(response, NONCE_COOKIE, cookie_nonce)
    _clear_signin_cookie(response, MAILBOX_COOKIE)
    return response


@router.get("/google")
async def google_signin(
    request: Request, verify: str | None = None, to: str | None = None
) -> Response:
    response = await _start_signin(
        request,
        status_code=302,
        verify=verify,
        visitor=_signin_visitor(request),
        to=to,
    )
    _clear_signin_cookie(response, CLAIM_COOKIE)
    return response


@router.post("/google/claim")
async def google_claim(request: Request, verify: str | None = None) -> Response:
    """Sign in through a claim link (signup admission functions). The site's claim
    page form-posts the link's token as ``claim``. A token of no claim's shape
    lands on `/login?error=claim_refused`; any other starts the sign-in as
    `GET /auth/google` does, answered as a 303 (the form's POST becomes a GET
    to Google), and waits in :data:`CLAIM_COOKIE` for the callback.

    The claim is decided once at the callback, in the transaction that creates
    the user. The production API authenticates the relay before reading the
    bounded form. A malformed claim spends no state or rate-limit debit."""
    visitor = _signin_visitor(request)
    content_type = (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    )
    if content_type == "multipart/form-data":
        raise HTTPException(400, "claim requires a URL-encoded form")
    if content_type != "application/x-www-form-urlencoded":
        return _refuse("/login", "error", "claim_refused")
    body = await bounded_body(request, CLAIM_MAX_BODY_BYTES)
    if body is None:
        raise HTTPException(400, "claim form too large")
    try:
        fields = parse_qsl(
            body.decode("ascii"),
            keep_blank_values=True,
            max_num_fields=CLAIM_MAX_FIELDS,
        )
    except ValueError:
        raise HTTPException(400, "malformed claim form") from None
    claims = [value for name, value in fields if name == "claim"]
    if any(len(value.encode("utf-8")) > CLAIM_MAX_VALUE_BYTES for _, value in fields):
        raise HTTPException(400, "claim form value too large")
    if len(claims) != 1 or not signup_admissions.wellformed(claims[0]):
        return _refuse("/login", "error", "claim_refused")
    claim = claims[0]
    response = await _start_signin(
        request, status_code=303, verify=verify, visitor=visitor
    )
    _set_signin_cookie(response, CLAIM_COOKIE, claim)
    return response


@router.get("/google/callback")
async def google_callback(
    request: Request,
    state: Optional[str] = None,
    code: Optional[str] = None,
    error: Optional[str] = None,
) -> Response:
    response = await _signin_callback(request, state=state, code=code, error=error)
    # A claim rides one callback, whatever it answers, so a refused claim
    # never rides a later sign-in.
    _clear_signin_cookie(response, CLAIM_COOKIE)
    _clear_signin_cookie(response, NONCE_COOKIE)
    return response


async def _signin_callback(
    request: Request,
    *,
    state: Optional[str],
    code: Optional[str],
    error: Optional[str],
) -> Response:
    """The sign-in callback's answer, before `google_callback` deletes the
    claim cookie from it."""
    client_id, client_secret, redirect_uri = google_client.configured(
        google_client.SIGNIN_CALLBACK_PATH
    )
    row = await _consume_callback(
        request,
        state=state,
        code=code,
        error=error,
        expected_provider=identity.PROVIDER_GOOGLE,
        expected_purpose="signin",
        cookie_nonce=request.cookies.get(NONCE_COOKIE),
    )
    if isinstance(row, Response):
        return row

    # The provider call sits between the two transactions, never inside one.
    try:
        async with httpx.AsyncClient() as client:
            id_token = await google_oidc.exchange_code(
                client,
                code=code,
                redirect_uri=redirect_uri,
                client_id=client_id,
                client_secret=client_secret,
            )
        who = google_oidc.verify_id_token(
            google_oidc.decode_id_token(id_token),
            client_id=client_id,
            nonce=google_oidc.nonce_for(state),
        )
    except StorydumpError as exc:
        # The message names the refusal; the token itself is never logged.
        logger.warning("google sign-in: exchange refused (%s)", type(exc).__name__)
        return _fail("exchange_failed")

    claim = request.cookies.get(CLAIM_COOKIE)
    if not signup_admissions.wellformed(claim):
        claim = None

    # Existing subjects retain their accounts and memberships even when they
    # cannot receive email. Only continuing an invitation or explicitly
    # asking to verify requires proof on these sign-ins.
    nonce = request.cookies.get(NONCE_COOKIE, "")
    verify = nonce.startswith("verify-") or bool(
        request.cookies.get(INVITE_MARKER_COOKIE)
    )
    landing = API_TOKENS_LANDING if nonce.startswith("api-tokens-") else SIGNIN_LANDING
    sender = getattr(request.app.state, "email", None)
    signup_open = _local_signup_open(request)
    engine = require_engine(request)
    async with engine.begin() as conn:
        await signin_mailbox.retire_superseded(conn, who=who)
        if not who.email or who.email_authoritative:
            return await _finish_signin(
                conn, who, claim=claim, signup_open=signup_open, path=landing
            )
        user_id = await _subject_only_user(
            conn, who, claim, allow_signup=not verify, signup_open=signup_open
        )
        if user_id is not None and (
            not verify
            or await identity.has_email_proof(conn, user_id=user_id, email=who.email)
        ):
            return await _signin_session(conn, user_id, path=landing)
        challenge = None
        if sender is not None:
            needs_claim = not (
                user_id is not None
                or signup_open
                or await identity.email_admitted(conn, email=who.email)
            )
            eligible = not needs_claim or (
                claim is not None
                and await signup_admissions.claim_available(conn, token=claim)
            )
            if eligible:
                try:
                    challenge = await signin_mailbox.prepare(
                        conn, state=state, who=who, claim=claim, limit_claim=needs_claim
                    )
                except signin_mailbox.ClaimMailLimitReached:
                    eligible = False
            if not eligible:
                # Ineligible and over-limit links return the same prompt. Neither
                # spends the signup spot. Other mail failures retain the sign-in fallback.
                return _mailbox_prompt(
                    signin_mailbox.continuation(state=state, who=who, claim=claim)
                )
    if challenge is not None:
        try:
            await sender.send(
                to=who.email,
                subject="Your Storydump sign-in code",
                body=f"Enter {challenge.code} in the browser where you started signing in. "
                "The code expires in 10 minutes. If you did not start this sign-in, ignore this email.",
            )
        except Exception:
            # A provider error can contain the recipient or message body.
            logger.warning("google sign-in: mailbox verification email delivery failed")
        else:
            return _mailbox_prompt(challenge.cookie)
    if verify and (user_id is not None or claim or signup_open):
        # Delivery failed. Recheck the subject or independent signup right and
        # give the person their session while the invitation remains pending.
        async with engine.begin() as conn:
            user_id = await _subject_only_user(
                conn, who, claim, allow_signup=True, signup_open=signup_open
            )
            if user_id is not None:
                return await _signin_session(
                    conn, user_id, path="/login/mailbox?error=unavailable"
                )
    return _fail("mailbox_unavailable")


def _mailbox_prompt(cookie: str) -> Response:
    response = RedirectResponse(_landing("/login/mailbox"), status_code=302)
    _set_signin_cookie(
        response, MAILBOX_COOKIE, cookie, max_age=signin_mailbox.TTL_SECONDS
    )
    return response


def _local_signup_open(request: Request) -> bool:
    return settings.TARGET_SIGNUP_OPEN and not request.app.state.is_production


async def _subject_only_user(
    conn, who, claim, *, allow_signup: bool, signup_open: bool
) -> str | None:
    """A third-party address can revoke old proof but grants no signup rights here."""
    try:
        return await _upsert_or_claim(
            conn,
            claim=claim if allow_signup else None,
            signup_open=allow_signup and signup_open,
            sub=who.sub,
            email=None,
            observed_email=who.email,
            display_name=who.display_name,
        )
    except identity.SignupNotAdmitted:
        return None


async def _upsert_or_claim(
    conn, *, claim: Optional[str], signup_open: bool, **fields
) -> Optional[str]:
    """`identity.upsert_google_identity` with *fields*; when the sign-up gate
    refuses and there is a *claim*, the claim is asked instead. None when the
    claim is refused; without a claim the gate's refusal propagates.

    The claim and the user are one savepoint. An `IdentityCollision` while
    creating the user rolls the claim back with it and propagates, so a claim
    is never spent without its user."""
    try:
        return await identity.upsert_google_identity(
            conn, signup_open=signup_open, **fields
        )
    except identity.SignupNotAdmitted:
        if not claim:
            raise
    # The refused upsert holds the subject lock until this transaction ends.
    async with conn.begin_nested():
        if not await signup_admissions.claim(conn, token=claim):
            return None
        return await identity.upsert_google_identity(conn, signup_open=True, **fields)


@router.post("/google/mailbox")
async def google_mailbox(request: Request) -> Response:
    require_same_origin(request)
    visitor = _signin_visitor(request)
    # The relay sends a single form field. Bound the wire body too: multipart's
    # field limits do not apply to application/x-www-form-urlencoded.
    body = await bounded_body(request, MAILBOX_MAX_BODY_BYTES)
    match = re.fullmatch(rb"code=([0-9]{8})", body or b"")
    if match is None:
        return _refuse("/login/mailbox", "error", "code")
    async with require_engine(request).begin() as conn:
        await preauth_guard(conn, request, detail=SIGNIN_LIMITED, client=visitor)
        proved = await signin_mailbox.consume(
            conn,
            cookie=request.cookies.get(MAILBOX_COOKIE, ""),
            code=match.group(1).decode("ascii"),
        )
        if proved is None:
            return _refuse("/login/mailbox", "error", "code")
        who, claim = proved
        response = await _finish_signin(
            conn,
            who,
            claim=claim,
            signup_open=_local_signup_open(request),
            mailbox_proven=True,
        )
    _clear_signin_cookie(response, MAILBOX_COOKIE)
    return response


async def _signin_session(
    conn, user_id: str, *, path: str = SIGNIN_LANDING
) -> Response:
    value = await sessions.issue(conn, user_id=user_id)
    response = RedirectResponse(_landing(path), status_code=302)
    set_session_cookie(response, value)
    return response


async def _finish_signin(
    conn,
    who,
    *,
    claim,
    signup_open: bool,
    mailbox_proven: bool = False,
    path: str = SIGNIN_LANDING,
) -> Response:
    try:
        user_id = await _signed_in_user(
            conn,
            who,
            claim=claim,
            signup_open=signup_open,
            mailbox_proven=mailbox_proven,
        )
    except identity.SignupNotAdmitted:
        return _refuse("/login", "error", "not_admitted")
    except identity.IdentityCollision:
        return _fail("identity_collision")
    if user_id is None:
        return _refuse("/login", "error", "claim_refused")
    return await _signin_session(conn, user_id, path=path)


async def _signed_in_user(
    conn,
    who: google_oidc.GoogleIdentity,
    *,
    claim: Optional[str],
    signup_open: bool,
    mailbox_proven: bool = False,
) -> Optional[str]:
    """The user *who* signs in as (`identity.upsert_google_identity`), or None
    when the claim link *claim* is refused: used, replaced, unknown, or its
    spot taken (signup admission functions).

    The upsert's refusals propagate, but for one: when the sign-up gate
    refuses a new account that carries a claim and a verified email, the claim
    is asked instead (`_upsert_or_claim`)."""
    if who.email and not (who.email_authoritative or mailbox_proven):
        raise identity.SignupNotAdmitted("mailbox proof required")
    return await _upsert_or_claim(
        conn,
        claim=claim if who.email else None,
        signup_open=signup_open,
        sub=who.sub,
        email=who.email,
        display_name=who.display_name,
        mailbox_proven=mailbox_proven,
    )


@router.post("/signout")
async def signout(request: Request, everywhere: bool = False) -> Response:
    """Revocation is the logout (`session_tokens.revoked_at`); clearing the
    cookie is a courtesy. No principal required: an already-dead session is
    signed out the same way, and nothing is disclosed either way.

    ``?everywhere=true`` revokes every live session of the presenting user —
    every browser and device they are signed in on, this one included —
    and withdraws their delegated reads and live personal API tokens in
    the same transaction. Workspace service identities are independent.
    A dead presented session revokes
    nothing, so a stale cookie cannot reach its siblings, and the answer's
    ``revoked`` count says so: the front end shows 0 as not done.

    A session carried by the COOKIE must come from an admitted origin
    (`require_same_origin`): a forged post from a sibling host would
    otherwise sign a person out of everything with one hidden form.
    """
    engine = require_engine(request)
    value = presented_token(request)
    counts = owner_connections.SignOutCounts()
    if value is not None:
        require_same_origin(request)
        digest = sessions.session_hash(value)
        async with engine.begin() as conn:
            if everywhere:
                counts = await owner_connections.sign_out_counts(
                    conn, token_hash=digest
                )
            else:
                await sessions.revoke(conn, token_hash=digest)
    body = {"signed_out": True}
    if everywhere:
        body.update(revoked=counts.revoked, revoked_tokens=counts.revoked_tokens)
    response = JSONResponse(body)
    clear_session_cookie(response)
    return response


@router.get("/google-drive/callback")
async def google_drive_callback(
    request: Request,
    state: Optional[str] = None,
    code: Optional[str] = None,
    error: Optional[str] = None,
) -> Response:
    """The Drive connect leg's return: consume the state, check the returning
    browser is the one that started the flow, exchange the code, write the
    credential. The Instagram leg's checks: the returning session must be the
    state's user, and that user must still hold the purpose's floor inside the
    write."""
    client_id, client_secret, redirect_uri = google_client.configured(
        google_client.DRIVE_CALLBACK_PATH
    )
    row = await _consume_callback(
        request,
        state=state,
        code=code,
        error=error,
        expected_provider=google_drive_oauth.PROVIDER,
        expected_purpose=set(commands.CONNECT_PURPOSE_KIND),
        flow=DRIVE_FLOW,
        require_presenter=True,
    )
    if isinstance(row, Response):
        return row
    if row["reconnect_target"] is None or str(row["reconnect_target"]) != str(
        row["workspace_id"]
    ):
        # The grant is the WORKSPACE's (workspace Drive grant): the issue leg pins the
        # workspace as its own target. A state that names anything else — a
        # source id, or nothing — is
        # not one this leg can act on.
        logger.warning(
            "drive connect: state does not pin its workspace as the grant's owner"
        )
        return _fail("state_refused", flow=DRIVE_FLOW)

    try:
        # PKCE: read before the code is spent.
        code_verifier = code_verifier_of(row)
    except OAuthStateRefused as exc:
        logger.warning("drive connect: state refused: %s", exc)
        return _fail("state_refused", flow=DRIVE_FLOW)

    # The provider call sits between the two transactions, never inside one.
    try:
        async with httpx.AsyncClient() as client:
            grant = await google_drive_oauth.exchange_code(
                client,
                code=code,
                redirect_uri=redirect_uri,
                client_id=client_id,
                client_secret=client_secret,
                code_verifier=code_verifier,
            )
    except StorydumpError as exc:
        # The message names the refusal; no token rides in it. A Drive
        # refusal maps through the leg's own table; the floor's (host,
        # budget) carry no Drive reason and fall to `exchange_failed`.
        logger.warning("drive connect: exchange refused: %s", exc)
        return _fail(
            google_drive_oauth.REDIRECT_REASON.get(
                getattr(exc, "reason", None), "exchange_failed"
            ),
            flow=DRIVE_FLOW,
        )

    # The credential lands inside the state's own workspace, as the state's
    # user: the audit trigger names the actor, and `p_tenant` binds the row.
    workspace_id = str(row["workspace_id"])
    uow = unit_of_work(
        require_engine(request),
        workspace_id,
        actor_kind="user",
        actor_user_id=str(row["user_id"]),
        channel=principal_mod.WEB_CHANNEL,
    )
    try:
        async with uow.begin() as session:
            # The floor of the command the state's purpose stands for, at issue
            # AND at callback, as the Instagram leg: a demoted admin's pending
            # state must not land a grant.
            await tenant_resolution.authorize_member(
                session,
                workspace_id,
                str(row["user_id"]),
                minimum_role=commands.connect_floor(row["purpose"]),
            )
            workspace_state = await source_state.lock_workspace_sources(
                session, workspace_id=workspace_id
            )
            if not await connect_state_current(
                session, state=row["state"], workspace_id=workspace_id
            ):
                return _fail("state_refused", flow=DRIVE_FLOW)
            # Deletion can win during the exchange. The workspace lock now
            # holds through both the credential write and the folder rearm.
            if workspace_state != "active":
                return _fail(_ATTACH_REASON["workspace_inactive"], flow=DRIVE_FLOW)
            # The state's user is the granter (`oauth_credentials.granted_by_user_id`): the presenter
            # check above proved the returning browser is theirs, so the
            # Google account just consented is theirs, and only they browse it.
            await google_drive_oauth.store_credential(
                session,
                workspace_id=row["workspace_id"],
                grant=grant,
                granted_by=str(row["user_id"]),
            )
            # In THIS transaction — `store_credential`'s contract,
            # workspace-wide: every gdrive folder becomes eligible again beside
            # the write that makes it so.
            await media_sync.rearm_after_connect(
                session, workspace_id=row["workspace_id"]
            )
    except TenantResolutionError as exc:
        logger.warning("drive connect: callback authorization refused: %s", exc)
        return _fail("state_refused", flow=DRIVE_FLOW)

    return RedirectResponse(
        _landing("/dashboard/settings?connected=gdrive"), status_code=302
    )


@router.get("/instagram-login/callback")
async def instagram_login_callback(
    request: Request,
    state: Optional[str] = None,
    code: Optional[str] = None,
    error: Optional[str] = None,
) -> Response:
    """The Instagram connect leg's return: consume the state,
    check the returning browser is the one that started the flow, exchange
    the code for a long-lived token and its owner, land that identity on a
    destination — the one the state pinned, or (untargeted: the workspace-
    level ADD) the row this account already has here or a new one — and write
    the credential. The presenting-session check is `_consume_callback`'s; the
    callback-time checks follow."""
    app_id, app_secret, redirect_uri = instagram_client.configured()
    row = await _consume_callback(
        request,
        state=state,
        code=code,
        error=error,
        expected_provider=ig_login_oauth.PROVIDER,
        expected_purpose=set(commands.CONNECT_PURPOSE_KIND),
        flow=INSTAGRAM_FLOW,
        require_presenter=True,
    )
    if isinstance(row, Response):
        return row

    # The provider calls sit between the two transactions, never inside one.
    try:
        async with httpx.AsyncClient() as client:
            grant = await ig_login_oauth.exchange_code(
                client,
                code=code,
                redirect_uri=redirect_uri,
                client_id=app_id,
                client_secret=app_secret,
            )
    except StorydumpError as exc:
        logger.warning("instagram connect: exchange refused: %s", exc)
        if (
            isinstance(exc, ig_login_oauth.IgOAuthRefused)
            and exc.reason == ig_login_oauth.PERMISSIONS_UNCONFIRMED
        ):
            return _fail(exc.reason, flow=INSTAGRAM_FLOW)
        return _fail("exchange_failed", flow=INSTAGRAM_FLOW)

    workspace_id = str(row["workspace_id"])
    # Pinned: the state named the destination to connect or reconnect.
    # Unpinned: the workspace-level ADD. One landing function decides; the
    # credential write below is the same either way.
    target = row["reconnect_target"]
    capability = getattr(request.app.state, "past_posts_capability", None)
    result_id = None
    uow = unit_of_work(
        require_engine(request),
        workspace_id,
        actor_kind="user",
        actor_user_id=str(row["user_id"]),
        channel=principal_mod.WEB_CHANNEL,
    )
    try:
        async with uow.begin() as session:
            # The floor of the command the state's purpose stands for,
            # checked at issue AND at callback. The row pins the workspace and
            # the user; what can change between the two is the membership,
            # and a demoted admin's pending state must not land a credential.
            await tenant_resolution.authorize_member(
                session,
                workspace_id,
                str(row["user_id"]),
                minimum_role=commands.connect_floor(row["purpose"]),
            )
            # Take the lock shared with deauthorization on every connection.
            # A live history source also lands the recorded history choice.
            past_posts = (
                await connect_choice.live_revision(
                    session,
                    workspace_id=workspace_id,
                    capability=capability,
                    connecting=True,
                )
                is not None
            )
            if not await connect_state_current(
                session,
                state=row["state"],
                workspace_id=workspace_id,
                ig_account_ref=grant.ig_user_id,
            ):
                return _fail("state_refused", flow=INSTAGRAM_FLOW)
            account_id, _ = await provisioning.connect_destination(
                session,
                workspace_id=workspace_id,
                ig_account_id=None if target is None else str(target),
                provider_account_ref=grant.ig_user_id,
                handle=grant.username,
            )
            # Read BEFORE the credential lands, from the account, never from
            # the state's purpose: had it been granted before? A pre-rollout
            # grant is an existing connection, and its past-posts source lands Off.
            had_prior_grant = past_posts and (
                await ig_login_oauth.connect_purpose(
                    session, workspace_id=workspace_id, ig_account_id=account_id
                )
                == "reconnect"
            )
            # One write for connect AND reconnect: the upsert replaces an
            # existing credential in place (same row id, no gap).
            credential_id = await ig_login_oauth.store_credential(
                session,
                workspace_id=workspace_id,
                ig_account_id=account_id,
                token=grant.access_token,
                expires_at=grant.expires_at,
            )
            # Publish-only connections need the same revocation evidence.
            # A history generation, when present, shares this authorization.
            authorization = PastPostsAuthorization(
                str(uuid.uuid4()),
                app_id,
                grant.ig_user_id,
                utcnow(),
            )
            await identity_mappings.record_oauth_exchange(
                session,
                workspace_id=workspace_id,
                ig_account_id=account_id,
                credential_id=credential_id,
                authorization=authorization,
                app_scoped_id=grant.app_scoped_id,
            )
            if past_posts:
                result_id = await connect_choice.land_choice(
                    session,
                    workspace_id=workspace_id,
                    ig_account_id=account_id,
                    state=row,
                    authorization=authorization,
                    had_prior_grant=had_prior_grant,
                    session_id=row["presenter_session_id"],
                    capability=capability,
                )
    except TenantResolutionError as exc:
        logger.warning("instagram connect: callback authorization refused: %s", exc)
        return _fail("state_refused", flow=INSTAGRAM_FLOW)
    except provisioning.ProvisioningRefused as exc:
        if exc.reason not in _ATTACH_REASON:
            raise
        logger.warning("instagram connect: landing refused: %s", exc)
        return _fail(_ATTACH_REASON[exc.reason], flow=INSTAGRAM_FLOW)
    except PastPostsRefused as exc:
        # The unit of work rolled back whole: no destination, credential,
        # source or result from this callback landed.
        if exc.reason == "past_posts_identity_unverified":
            logger.warning("instagram connect: grant identity unverified")
            return _fail("exchange_failed", flow=INSTAGRAM_FLOW)
        logger.warning("instagram connect: history setup refused: %s", exc.reason)
        return _fail("history_setup_failed", flow=INSTAGRAM_FLOW)

    if result_id is not None:
        return RedirectResponse(
            _landing(f"/dashboard/settings?tab=accounts&connection={result_id}"),
            status_code=302,
        )
    return RedirectResponse(
        _landing("/dashboard/settings?connected=instagram"), status_code=302
    )


#: Connection refusals on the error page. Each is a
#: DIFFERENT remedy, which is why they are not folded into `state_refused`
#: ("start again and it should work" is false for every one of them). A
#: reason outside this table is not a grant outcome at all — `slot_not_seeded`
#: is a programming error — and is answered as one, never as "start again".
_ATTACH_REASON = {
    "duplicate_destination": "already_connected",
    "wrong_account": "wrong_account",
    "not_found": "destination_gone",
    "workspace_inactive": "workspace_closing",
}


async def _presenting_session(request: Request) -> Optional[sessions.Session]:
    """The session the returning browser carries — its id and its user — or
    None.

    Resolved as `current_principal` resolves a SESSION (the same cookie, the
    same `sessions.resolve`), on the engine directly: this runs before any
    tenant is known. An API token (`sdt_…`) is not a browser and never
    reaches an OAuth callback; here it hashes as a session and is None. A refusal of any kind is None — the caller's answer is
    the same closed `state_refused` either way, so a prober learns nothing.
    """
    value = presented_token(request)
    if value is None:
        return None
    try:
        async with require_engine(request).begin() as conn:
            return await sessions.resolve(conn, token_hash=sessions.session_hash(value))
    except TenantResolutionError:
        return None
