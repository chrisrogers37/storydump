"""Exact-address Team decisions. Fictional owners and an in-memory mail provider."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from src.config.settings import settings
from src.services.target import (
    email_sender,
    invitations,
    owner_actions as actions,
    owner_reads,
)
from tests.owner_reads import actions_postgres as base, postgres

cluster = postgres.cluster
store = postgres.store
owner = base.owner
access = base.owner
web = postgres.web
pytestmark = pytest.mark.asyncio


@pytest.fixture
def email():
    return f"member-{uuid4().hex}@example.org"


@pytest.fixture
def delivery(owner, cluster, monkeypatch):
    access, person = owner
    monkeypatch.setattr(settings, "WEB_APP_URL", "https://example.org")
    attempts = []

    class Mail:
        async def send(self, *, to, subject, body):
            with cluster.admin.connect() as db:
                state = db.scalar(
                    text(
                        "SELECT state FROM workspace_invitations WHERE workspace_id=:ws AND email=:email"
                    ),
                    dict(ws=person.studio, email=to),
                )
            assert state == "pending"
            assert "/join/" in body
            attempts.append(to)
            return "fictional-mail"

    access.email_sender = Mail()
    return attempts


async def _status(access, grant, email):
    return await actions.perform(access, grant, "team_status", dict(email=email))


async def _review(access, grant, email, action):
    result = await actions.perform(
        access, grant, "preview_team", dict(email=email, action=action)
    )
    assert result["target"] == email.strip().lower()
    assert result["state"] == "pending" and not result["publishing"]
    return result


@pytest.mark.parametrize("audience", ["cli", "mcp"])
async def test_invitation_once_after_commit_then_withdraw(
    owner, cluster, email, delivery, audience
):
    access, person = owner
    grant = await base.connect(owner, audience, permission="team:manage")
    assert await _status(access, grant, email) == dict(
        membership="none", invitation="none", email_delivery="none"
    )
    pending = await _review(access, grant, email.upper(), "invite")
    assert not delivery
    for operation in ("apply_change", "apply_change", "change_status"):
        receipt = await actions.perform(access, grant, operation, base.key(pending))
        assert receipt == pending | {"state": "verified"}
    assert delivery == [email]
    assert await _status(access, grant, email) == dict(
        membership="none", invitation="pending", email_delivery="sent"
    )
    with pytest.raises(ValueError):
        await _review(access, grant, email, "invite")
    revoke = await _review(access, grant, email, "revoke_invitation")
    assert (await actions.perform(access, grant, "apply_change", base.key(revoke)))[
        "state"
    ] == "verified"
    assert (await _status(access, grant, email))["invitation"] == "revoked"
    assert delivery == [email]
    with cluster.admin.connect() as db:
        saved = str(
            db.execute(
                text(
                    "SELECT params,proposal FROM owner_changes WHERE workspace_id=:ws"
                ),
                dict(ws=person.studio),
            ).all()
        )
    for private in ("join_url", "invite_token", "/join/", "fictional-mail"):
        assert private not in saved


async def test_team_removal_is_exact_in_one_workspace(owner, cluster, email):
    access, person = owner
    args = dict(ws=person.studio, u=person.peer.user_id, email=email)
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(
            text(
                "UPDATE users SET primary_email=:email,email_verified_for=:email,email_verified_until=now()+interval '1 hour' WHERE id=:u"
            ),
            args,
        )
    grant = await base.connect(owner, permission="team:manage", chat=False)
    assert (await _status(access, grant, email))["membership"] == "member"
    pending = await _review(access, grant, email, "remove_member")
    with pytest.raises(PermissionError):
        await actions.perform(access, grant, "apply_change", base.key(pending))
    receipt = await actions.browser_decide(
        access, person.actor, person.studio, grant.ref, pending["change_ref"], "apply"
    )
    assert receipt == pending | {"state": "verified"}
    assert "Telegram group" in receipt["effects"]
    assert (await _status(access, grant, email))["membership"] == "none"
    with cluster.admin.connect() as db:
        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM workspace_members WHERE user_id=:u AND workspace_id=:ws"
                ),
                {"u": person.peer.user_id, "ws": person.gallery},
            )
            == 1
        )


async def test_wrong_authority_and_stale_request_never_mail(owner, email, delivery):
    access, _ = owner
    other = await base.connect(owner, "cli")
    for operation in ("preview_team", "team_status"):
        with pytest.raises(PermissionError):
            await actions.perform(access, other, operation, dict(email=email))
    grant = await base.connect(owner, permission="team:manage")
    for bad in (
        dict(role="admin"),
        dict(email="two@example.org,one@example.org"),
        dict(user_id="untrusted"),
    ):
        with pytest.raises(ValueError):
            await actions.perform(
                access, grant, "preview_team", dict(email=email, action="invite") | bad
            )
    first = await _review(access, grant, email, "invite")
    second = await _review(access, grant, email, "invite")
    await actions.perform(access, grant, "apply_change", base.key(first))
    assert (await actions.perform(access, grant, "apply_change", base.key(second)))[
        "state"
    ] == "stale"
    assert delivery == [email]


@pytest.mark.parametrize(
    ("failure", "outcome"),
    [
        ("provider_response_malformed", "unknown"),
        ("provider_rejected", "failed"),
        ("over_budget", "over_budget"),
    ],
)
async def test_dispatch_outcome_without_resend(
    owner, email, monkeypatch, failure, outcome
):
    access, _ = owner
    monkeypatch.setattr(settings, "WEB_APP_URL", "https://example.org")
    attempts = []

    class Mail:
        async def send(self, *, to, subject, body):
            attempts.append(to)
            raise email_sender.EmailRefused(failure)

    async def budget(*args, **kwargs):
        return "person" if failure == "over_budget" else None

    monkeypatch.setattr(email_sender, "debit_budget", budget)
    access.email_sender = Mail()
    grant = await base.connect(owner, permission="team:manage", chat=False)
    pending = await _review(access, grant, email, "invite")
    assert "workspace and inviter names" in pending["effects"]
    for _ in range(2):
        receipt = await actions.browser_decide(
            access,
            owner[1].actor,
            grant.workspace_id,
            grant.ref,
            pending["change_ref"],
            "apply",
        )
        assert receipt == pending | {"state": "verified"}
    assert (await _status(access, grant, email))["email_delivery"] == outcome
    assert attempts == ([] if failure == "over_budget" else [email])


async def test_unproven_address_is_not_a_removal_selector(owner, cluster, email):
    access, person = owner
    args = dict(u=person.peer.user_id, email=email)
    with cluster.admin.begin() as db:
        db.execute(
            text(
                "UPDATE users SET primary_email=:email,email_verified_for=:email,email_verified_until=now()+interval '1 hour' WHERE id=:u"
            ),
            args,
        )
    grant = await base.connect(owner, permission="team:manage")
    pending = await _review(access, grant, email, "remove_member")
    with cluster.admin.begin() as db:
        db.execute(
            text(
                "UPDATE users SET email_verified_until=NULL,email_verified_for=NULL WHERE id=:u"
            ),
            args,
        )
    assert (await _status(access, grant, email))["membership"] == "private"
    for action in ("remove_member", "invite"):
        with pytest.raises(ValueError):
            await _review(access, grant, email, action)
    assert (await actions.perform(access, grant, "apply_change", base.key(pending)))[
        "state"
    ] == "stale"


async def test_invitation_binds_names_and_protects_only_active_invites(
    owner, cluster, email, delivery
):
    access, person = owner
    grant = await base.connect(owner, permission="team:manage")
    args = dict(ws=person.studio, email=email, invite=str(uuid4()), marker=uuid4().hex)
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(
            text("""INSERT INTO workspace_invitations(id,workspace_id,email,token_hash,role,delivery_channel,expires_at)
        VALUES (:invite,:ws,:email,:marker,'admin','email',now()+interval '1 day')"""),
            args,
        )
    for action in ("revoke_invitation", "invite"):
        with pytest.raises(ValueError):
            await _review(access, grant, email, action)
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(
            text("UPDATE workspace_invitations SET state='revoked' WHERE id=:invite"),
            args,
        )
    pending = await _review(access, grant, email, "invite")
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(text("UPDATE workspaces SET name='New studio' WHERE id=:ws"), args)
    assert (await actions.perform(access, grant, "apply_change", base.key(pending)))[
        "state"
    ] == "stale"
    assert not delivery


@pytest.mark.parametrize("web", ["sd3"], indirect=True)
@pytest.mark.parametrize("alias", ["studio"])
async def test_exact_team_grants_on_both_clients(
    web, tmp_path, monkeypatch, alias, email
):
    monkeypatch.setattr(settings, "WEB_APP_URL", None)
    invoke, consent, _ = postgres.installed_clients(web, tmp_path, monkeypatch, alias)
    linked = await invoke(
        "connect",
        "--alias",
        alias,
        "--access",
        "manage",
        "--allow",
        "team",
        "--confirm-in",
        "chat",
    )
    pair = await postgres.approve_mcp(
        web, consent, owner_reads.MANAGEMENT_BASE | {"team:manage", "changes:confirm"}
    )
    listing = (await invoke("list", "--workspace", alias))["data"]["tools"]
    discovered = (await postgres.api_read(web, web.mcp, pair, "tools/list")).json()[
        "result"
    ]["tools"]
    for catalog, ref in (
        (listing, linked["data"]["workspace_ref"]),
        (discovered, pair["workspace_ref"]),
    ):
        for tool in catalog:
            assert tool["inputSchema"]["properties"]["workspace"].pop("const") == ref
    assert listing == discovered and len(listing) == 14
    assert "change_targets" not in {t["name"] for t in listing}

    async def cli(name, **options):
        args = [
            arg for k, v in options.items() for arg in ("--" + k.replace("_", "-"), v)
        ]
        return (await invoke(name, "--workspace", alias, *args))["data"]

    async def mcp(name, **options):
        wire = (await postgres.api_read(web, web.mcp, pair, name, **options)).json()[
            "result"
        ]
        assert not wire["isError"]
        return wire["structuredContent"]["data"]

    for request, other, action, expected in (
        (cli, mcp, "invite", "pending"),
        (mcp, cli, "revoke_invitation", "revoked"),
    ):
        review = await request("preview_team", action=action, email=email)
        assert review["target"] == email and review["confirmation"] == "chat"
        result = await request("apply_change", **base.key(review))
        assert result == review | {"state": "verified"}
        assert (
            await other("team_status", email=email)
            == await request("team_status", email=email)
            == dict(
                membership="none", invitation=expected, email_delivery="not_configured"
            )
        )


async def test_acceptance_and_protected_grant(owner, cluster, email, monkeypatch):
    access, person = owner
    monkeypatch.setattr(settings, "WEB_APP_URL", "https://example.org")
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        member = str(
            db.scalar(
                text(
                    "INSERT INTO users(primary_email,email_verified_for,email_verified_until) VALUES(:email,:email,now()+interval '1 hour') RETURNING id"
                ),
                dict(email=email),
            )
        )

    class Mail:
        async def send(self, *, to, subject, body):
            assert to == email
            async with access.engine.begin() as tx:
                joined = await invitations.accept(
                    tx,
                    token=body.split("/join/")[1].split()[0],
                    user_id=member,
                    channel="web",
                )
                assert joined == {
                    "matched": True,
                    "role": "member",
                    "workspace_id": person.studio,
                }
            return "fictional-mail"

    access.email_sender = Mail()
    grant = await base.connect(owner, permission="team:manage")
    invite = await _review(access, grant, email, "invite")
    await actions.perform(access, grant, "apply_change", base.key(invite))
    assert await _status(access, grant, email) == dict(
        membership="member", invitation="accepted", email_delivery="sent"
    )
    removal = await _review(access, grant, email, "remove_member")
    with cluster.admin.begin() as db:
        db.execute(text("SET LOCAL app.actor_kind='migration'"))
        db.execute(
            text("""INSERT INTO oauth_credentials(workspace_id,provider,granted_by_user_id,encrypted_payload,expires_at)
             VALUES (:ws,'gdrive',:u,'fictional-unusable',now()+interval '1 day')"""),
            dict(ws=person.studio, u=member),
        )
    assert (await actions.perform(access, grant, "apply_change", base.key(removal)))[
        "state"
    ] == "stale"
    with pytest.raises(ValueError):
        await _review(access, grant, email, "remove_member")
