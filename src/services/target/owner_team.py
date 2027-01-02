"""An owner's exact-address Team actions. No directory, links, role or token grants."""

import re

from sqlalchemy import text

from src.services.target import (
    audit,
    identity,
    invitations,
    owner_proposals,
    readers,
    unit_of_work,
    vocabulary,
)

# One plain address. Do not accept display names, URLs, lists or hidden text.
_ADDRESS = re.compile(r"[a-z0-9._%+'-]+@[a-z0-9-]+(?:[.][a-z0-9-]+)+")
_SEND = {"sent", "not_configured", "over_budget", "failed"}


def _address(grant, email):
    if not {"changes:review", "team:manage"} <= grant.scopes:
        raise PermissionError
    if not isinstance(email, str) or not email.isascii() or not email.isprintable():
        raise ValueError("Use a single email address")
    address = email.strip().lower()
    if len(address) > vocabulary.MAX_EMAIL_LENGTH or not _ADDRESS.fullmatch(address):
        raise ValueError("Use a single email address")
    return address


async def _lookup(tx, ws, email, *, lock=False):
    # Only look for an address on this workspace's membership or invitation.
    # Never use an account-global address search or derive an identity from a link.
    args = dict(ws=ws, email=email)
    members = await readers.rows(
        tx,
        f"""SELECT m.user_id,m.role,m.created_at,m.xmin::text AS revision,
                   ({identity.EMAIL_VERIFIED_SQL}) AS proven
             FROM workspace_members m JOIN users u ON u.id=m.user_id
            WHERE m.workspace_id=:ws AND lower(u.primary_email)=:email
            ORDER BY m.user_id LIMIT 2"""
        + (" FOR SHARE OF u,m" if lock else ""),
        **args,
    )
    invite = await readers.row(
        tx,
        """SELECT i.id,i.role,i.state,i.updated_at,i.delivery_channel,
                  i.expires_at <= clock_timestamp() AS expired,
                  i.invited_by_user_id
             FROM workspace_invitations i
            WHERE i.workspace_id=:ws AND lower(i.email)=:email
            ORDER BY (i.state='pending') DESC,i.created_at DESC,i.id DESC LIMIT 1"""
        + (" FOR UPDATE OF i" if lock else ""),
        **args,
    )
    return members, invite


def _member(members):
    if not members:
        return "none"
    if len(members) > 1:
        return "ambiguous"
    if members[0]["role"] == "member" and members[0]["proven"]:
        return "member"
    return "private"


def _state(invite):
    if not invite:
        return "none"
    if invite["role"] != "member" or invite["delivery_channel"] != "email":
        return "private"
    if invite["state"] == "pending" and invite["expired"]:
        return "expired"
    return invite["state"]


async def status(tx, grant, params):
    if params.keys() != {"email"}:
        raise ValueError
    ws, email = grant.workspace_id, _address(grant, params["email"])
    members, invite = await _lookup(tx, ws, email)
    state, delivery = _state(invite), "none"
    if invite and state != "private":
        # Only this exact invitation's original send. Do not infer delivery
        # from acceptance or assume an interrupted provider request failed.
        recorded = await tx.scalar(
            text(
                """SELECT detail->>'delivery' FROM audit_events WHERE workspace_id=:ws
                 AND entity_kind='workspace_invitation' AND entity_id=:id
                 AND detail->>'event'='owner_invitation_dispatch' LIMIT 1"""
            ),
            {"ws": ws, "id": invite["id"]},
        )
        delivery = recorded if recorded in _SEND else "unknown"
    return dict(membership=_member(members), invitation=state, email_delivery=delivery)


async def _protected(tx, ws, user):
    # Removing the person who granted Drive would end that credential.
    # A service identity minted by them would be revoked too.
    return await tx.scalar(
        text(
            """SELECT EXISTS(SELECT FROM oauth_credentials
                  WHERE workspace_id=:ws AND granted_by_user_id=:u
                    AND provider='gdrive' AND state<>'revoked')
          OR EXISTS(SELECT FROM service_tokens WHERE workspace_id=:ws
                    AND created_by_user_id=:u AND revoked_at IS NULL)"""
        ),
        dict(ws=ws, u=user),
    )


def _sender_revision(workspace_name, inviter):
    # Bind the names shown to the recipient without sending them to the client.
    return owner_proposals._revision(
        (workspace_name or "").strip() or "your workspace", inviter or None
    )


async def prepare(tx, grant, params):
    if params.keys() != {"action", "email"}:
        raise ValueError("Expected one Team action")
    email, action = _address(grant, params["email"]), params["action"]
    ws = grant.workspace_id
    # The web command replaces pending links automatically. Serialize with it
    # and refuse a replacement that the owner has not explicitly reviewed.
    if action == "invite":
        await tx.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
            dict(key=f"invite:{ws}"),
        )
    members, invite = await _lookup(tx, ws, email, lock=True)
    state = _state(invite)
    extra = {}
    if action == "invite":
        if (
            members
            or (invite and invite["state"] == "pending" and not invite["expired"])
            or not await invitations.inviting_open(tx)
        ):
            raise ValueError("Use Team in Settings")
        sender = await readers.row(
            tx,
            f"""SELECT name, {identity.invitation_sender_name_sql("CAST(:u AS uuid)")} AS inviter
               FROM workspaces WHERE id=:ws""",
            ws=ws,
            u=grant.user_id,
        )
        extra["sender_revision"] = _sender_revision(sender["name"], sender["inviter"])
        kind, args = (
            "invite_member",
            dict(email=email, role="member", delivery_channel="email"),
        )
        before = "No matching member or active member invitation."
        after = "Create a member invitation and attempt one email."
        effects = (
            "The email may include the workspace and inviter names. "
            "Anyone able to use the invitation may gain member access. A verified change confirms creation only. "
            "Check team_status for the initial send attempt and acceptance. Never resend an uncertain invitation."
        )
    elif action == "revoke_invitation" and state == "pending":
        kind, args = action, dict(invitation_id=str(invite["id"]))
        before, after = "Pending member invitation.", "Withdraw this invitation."
        effects = (
            "The invitation link will stop working. Existing membership is unchanged."
        )
    elif action == "remove_member" and _member(members) == "member":
        member = str(members[0]["user_id"])
        if member == grant.user_id or await _protected(tx, ws, member):
            raise ValueError("Handle this membership in Settings")
        kind, args = action, dict(user_id=member)
        before, after = "Workspace member.", "Remove this member immediately."
        effects = (
            "They lose workspace access. Pending invitations they sent or received and their pending connection links "
            "for this workspace are withdrawn. A new invitation is needed to return. Other workspaces are unaffected. "
            "If they belong to a Telegram group, remove them there too or they will still see new Stories."
        )
    else:
        raise ValueError("Use Team in Settings")
    return dict(
        kind=kind,
        args=args,
        revision=owner_proposals._revision(members, invite),
        target=email,
        before=before,
        after=after,
        effects=effects,
        publishing=False,
        **extra,
    )


async def verify(tx, grant, proposal, result):
    ws, email = grant.workspace_id, proposal["target"]
    members, invite = await _lookup(tx, ws, email)
    kind, args = proposal["kind"], proposal["args"]
    if kind == "invite_member":
        mail = result.after_commit
        return (
            _state(invite) == "pending"
            and not members
            and result.data.get("role") == "member"
            and str(invite["invited_by_user_id"]) == grant.user_id
            and str(invite["id"]) == result.data.get("invitation_id")
            and (
                mail is None
                and result.data.get("delivery", {}).get("state") == "not_configured"
                or isinstance(mail, invitations.InvitationEmail)
                and mail.to == email
                and str(mail.invitation_id) == str(invite["id"])
                and str(mail.inviter_user_id) == grant.user_id
                and _sender_revision(
                    mail.params["workspace_name"], mail.params.get("inviter_name")
                )
                == proposal["sender_revision"]
            )
        )
    if kind == "revoke_invitation":
        return (
            result.data == args
            and _state(invite) == "revoked"
            and str(invite["id"]) == args["invitation_id"]
        )
    if kind == "remove_member":
        return (
            not members
            and result.data
            == dict(
                user_id=args["user_id"], removed_role="member", drive_disconnected=False
            )
            and not await tx.scalar(
                text(
                    "SELECT EXISTS(SELECT FROM workspace_members WHERE workspace_id=:ws AND user_id=:u)"
                ),
                dict(ws=ws, u=args["user_id"]),
            )
        )
    return False


async def dispatch(access, actor, workspace_id, invitation_id, mail):
    """Only the winning, committed decision has the in-memory email.

    A cancelled send or a lost audit write leaves an unknown result.
    Neither the email, link, recipient nor provider response is persisted here.
    """
    state = "not_configured"
    if mail is not None:
        result = await mail.run(access.email_sender, access.engine)
        delivery = result["delivery"]
        state = delivery["state"]
        if state == "failed" and delivery.get("reason") not in {
            "provider_rejected",
            "recipient_invalid",
        }:
            # A timeout, malformed acknowledgement or other lost reply is not
            # evidence that the provider refused the message. Leave it unknown.
            return
    if state not in _SEND:
        return
    async with access._tenant(actor, workspace_id) as tx:
        await unit_of_work.apply_gucs(tx, tenant_id=workspace_id, channel="cli")
        await audit.record(
            tx,
            workspace_id=workspace_id,
            entity_kind="workspace_invitation",
            entity_id_sql="CAST(:invitation AS uuid)",
            invitation=invitation_id,
            from_state=None,
            to_state=None,
            detail=dict(v=1, event="owner_invitation_dispatch", delivery=state),
        )
