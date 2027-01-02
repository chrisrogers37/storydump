"""Build the isolated owner group from trusted operation descriptors.

No registration or token lookup here. The caller supplies exact profile aliases
and a dedicated HTTP client, never Runtime.token() or a caller-specified URL.
"""

from __future__ import annotations

import base64
import os
import re
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack, suppress
from datetime import datetime
from pathlib import Path

import click
import httpx

from src.services.target import vocabulary
from storydump_cli.commands import begin
from storydump_cli.output import Failure, emit
from storydump_cli.owner_catalog import REVIEW_FIELDS

_REVIEW = {
    "preview_settings",
    "preview_reschedule",
    "preview_plan",
    "preview_mix",
    "preview_workspace",
    "preview_team",
    "preview_destination",
    "preview_item",
    "preview_source",
    "preview_story",
    "preview_publish",
    "apply_change",
    "decline_change",
    "change_status",
}
_IMAGES = {"story_preview", "review_image"}
_JPEG_LIMIT = 2 * 1024 * 1024
_HASH = re.compile("[0-9a-f]{64}")
_TEAM_EMAIL = re.compile(r"[a-z0-9._%+'-]+@[a-z0-9-]+(?:[.][a-z0-9-]+)+")


def _save_preview(path: Path, content: bytes):
    """Pin every directory without following links, then exclusively create."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        parent = None
        for part in path.parent.parts:
            parent = os.open(part, flags, dir_fd=parent)
            stack.callback(os.close, parent)
        fd = os.open(
            path.name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=parent,
        )
        with os.fdopen(fd, "wb") as file:
            created = os.fstat(fd)
            try:
                os.fchmod(fd, 0o600)
                file.write(content)
                file.flush()
            except BaseException:
                with suppress(OSError):
                    current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                    if os.path.samestat(created, current):
                        os.unlink(path.name, dir_fd=parent)
                raise


def _preview(data, options, output):
    """Consume the attachment locally. Only the matching summary may be printed."""
    if not isinstance(data, dict):
        raise ValueError
    if "review_url" in options:
        expected = {"review_url": options["review_url"], "caption": "not_sent"}
        fix = f"Choose a new local file or sign in to review {options['review_url']}"
    else:
        expected = {"change_ref": options["change_ref"], "review_code": None}
        fix = "Choose a new local file or review the proposal in Settings."
    if data == {**expected, "status": "unavailable"}:
        return
    if "review_code" in expected:
        # This opaque code belongs to one pending review on this connection.
        digest = data.get("review_code")
        if not isinstance(digest, str) or not _HASH.fullmatch(digest):
            raise ValueError
        expected["review_code"] = digest
    image = data.pop("image", None)
    if (
        data != {**expected, "status": "attached"}
        or not isinstance(image, dict)
        or image.keys() != {"type", "mimeType", "data"}
        or image["type"] != "image"
        or image["mimeType"] != "image/jpeg"
        or not isinstance(image["data"], str)
        or len(image["data"]) > 4 * ((_JPEG_LIMIT + 2) // 3)
    ):
        raise ValueError
    jpeg = base64.b64decode(image["data"], validate=True)
    if (
        len(jpeg) > _JPEG_LIMIT
        or not jpeg.startswith(b"\xff\xd8\xff")
        or not jpeg.endswith(b"\xff\xd9")
    ):
        raise ValueError
    try:
        _save_preview(Path(output), jpeg)
    except OSError:
        raise Failure(
            code=vocabulary.EXIT_REFUSED,
            reason="storage_unavailable",
            detail="Could not save the Story preview.",
            fix=fix,
        ) from None


def _check_team_status(data):
    allowed = {
        "membership": {"member", "private", "none", "ambiguous"},
        "invitation": {"pending", "expired", "accepted", "revoked", "none", "private"},
        "email_delivery": {
            "sent",
            "not_configured",
            "failed",
            "over_budget",
            "unknown",
            "none",
        },
    }
    if (
        not isinstance(data, dict)
        or data.keys() != allowed.keys()
        or any(data[key] not in values for key, values in allowed.items())
    ):
        raise ValueError


def _check_review(name, options, data):
    """Only render a receipt for the requested change and known wire shape."""
    if not isinstance(data, dict):
        raise ValueError
    queued = data.get("state") == "queued"
    publication = data.get("operation") == "preview_publish"
    if data.get("state") == "requested" and data.get("operation") not in {
        "preview_source",
        "preview_story",
    }:
        raise ValueError
    if data.get("operation") == "preview_mix" and data.get("publishing") is not True:
        raise ValueError
    if (queued and not publication) or (
        publication
        and (data.get("state") == "verified" or data.get("publishing") is not True)
    ):
        raise ValueError
    required = REVIEW_FIELDS.keys() if queued else REVIEW_FIELDS.keys() - {"review_url"}
    if data.keys() != required:
        raise ValueError
    for key, value in data.items():
        spec = REVIEW_FIELDS[key]
        if "anyOf" in spec:
            spec = spec["anyOf"][0]
        if spec["type"] == "boolean":
            if type(value) is not bool:
                raise ValueError
        elif (
            not isinstance(value, str)
            or not value
            or not value.isprintable()
            or ("enum" in spec and value not in spec["enum"])
            or ("maxLength" in spec and len(value) > spec["maxLength"])
            or ("pattern" in spec and not re.fullmatch(spec["pattern"], value))
        ):
            raise ValueError
    if (
        data["operation"] != "preview_mix"
        and max(len(data["before"]), len(data["after"])) > 200
    ):
        raise ValueError
    target = data["target"]
    if data["operation"] == "preview_destination" and (
        not re.fullmatch(r"@[A-Za-z0-9_][A-Za-z0-9_.]{0,29}", target)
        or name == "preview_destination"
        and (
            target != "@" + options["handle"].removeprefix("@")
            or data["publishing"] != (options["schedule"] == "start")
        )
    ):
        raise ValueError
    if data["operation"] == "preview_team":
        if (
            data["publishing"]
            or len(target) > vocabulary.MAX_EMAIL_LENGTH
            or not _TEAM_EMAIL.fullmatch(target)
            or (name == "preview_team" and target != options["email"].strip().lower())
        ):
            raise ValueError
    elif len(target) > 112:
        raise ValueError
    datetime.fromisoformat(data["expires_at"])
    if "change_ref" in options and options["change_ref"] != data["change_ref"]:
        raise ValueError
    if "review_code" in options and not publication:
        raise ValueError
    if name.startswith("preview_") and (
        data["operation"] != name or data["state"] != "pending"
    ):
        raise ValueError


class _Owner(click.Group):
    def parse_args(self, ctx, args):
        try:
            return super().parse_args(ctx, args)
        except click.ClickException:
            raise click.UsageError("Use owner --help.") from None

    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except click.ClickException:
            # Click's standard messages may echo arbitrary pasted values.
            raise click.UsageError(
                "Use owner --help and select one workspace."
            ) from None


def owner_command(
    tools: Sequence[dict],
    profiles: Mapping[str, str] | Callable[[], Mapping[str, str]],
    post: Callable[[str, dict], httpx.Response],
) -> click.Group:
    """Each profile selects exactly one pre-bound transport and opaque ref."""

    @click.group(name="owner", cls=_Owner)
    def owner():
        """Use a selected connection. Changes require owner permission.

        Start with owner connect --alias studio and approve one eligible
        workspace in Settings. Use its alias or reference with --workspace.
        After expiry, reconnect with a new alias. Requires an OS keychain.

        Owners can request setup summaries, workspace settings or recent Story
        outcomes. Approve the CLI and Codex separately using new connections.
        Story history gives browser links by default. Only request a preview
        when asked and when the connection includes media permission.

        A new management connection can request reviewed changes. Show the
        full preview. Wait for an explicit decision about that change before
        applying. Browser decisions happen in Settings. After an interrupted
        reply check change_status before taking any further action.
        For a Story, use preview_publish to review the destination and
        review_image to inspect the proposed photo if allowed. A queued
        receipt requires checking the outcome in Story history.

        With --allow team, check team_status by exact email or use
        preview_team to review a Member invitation, withdrawal or removal.
        The email address may remain in shell history and chat.

        Help describes this CLI. Use owner list to check which tools your
        connection supports. Use each read's own next_offset for later pages.

        \b
        Examples
          storydump owner list --workspace studio --json
          storydump owner connect --alias studio-ready --access planning-and-readiness
          storydump owner workspace_readiness --workspace studio-ready
          storydump owner connect --alias studio-all --access all-reads
          storydump owner story_history --workspace studio-all --limit 5
        """

    def add(verb, name, help_text, fields, scope=None):
        def run(workspace, json_mode, **options):
            if len(workspace) != 1:
                raise click.UsageError("Select one workspace.")
            for key, value in list(options.items()):
                if isinstance(value, tuple):
                    if len(value) > 1:
                        raise click.UsageError("Supply each argument only once.")
                    if value:
                        options[key] = value[0]
                    else:
                        del options[key]
            runtime = begin(click.get_current_context(), name)
            if scope == "team:manage":
                email = options["email"]
                if (
                    len(email) > vocabulary.MAX_EMAIL_LENGTH
                    or not email.isascii()
                    or not email.isprintable()
                    or not _TEAM_EMAIL.fullmatch(email.strip().lower())
                ):
                    raise click.UsageError("Supply one exact email address.")
            if name == "preview_mix" and not (
                options.keys() == {"target", "percentage"}
                or options.keys() == {"target", "action"}
                and options["action"] in ("enable", "disable")
                or options == {"action": "equal"}
            ):
                raise click.UsageError(
                    "Choose a source and percentage, a source and enable or disable, or equal alone."
                )
            if name == "preview_publish" and options.keys() not in (
                {"target"},
                {"item", "account"},
            ):
                raise click.UsageError(
                    "Choose one awaiting Story or one item and account."
                )
            if "review_code" in options and not _HASH.fullmatch(options["review_code"]):
                raise click.UsageError("Use the review code returned with this photo.")
            if name in _IMAGES:
                output = options.pop("output")
                key = "review_url" if name == "story_preview" else "change_ref"
                if (
                    len(json_mode) > 1
                    or not re.fullmatch(fields[key]["pattern"], options[key])
                    or output.startswith("-")
                    or "\0" in output
                    or os.path.basename(output) in ("", ".", "..")
                    or "://" in output
                ):
                    raise click.UsageError(
                        "Supply the exact review reference and a new local file."
                    )
            runtime.json_mode |= bool(json_mode)
            aliases = profiles() if callable(profiles) else profiles
            refs = set(aliases.values())
            if len(refs) != len(aliases) or refs.intersection(aliases):
                raise click.UsageError("Ambiguous workspace alias.")
            selection = workspace[0]
            ref = aliases.get(selection, selection)
            if ref not in refs:
                answer = vocabulary.error_envelope(
                    name,
                    code=vocabulary.EXIT_NOT_FOUND,
                    reason="not_found",
                    detail="Workspace not found.",
                    fix="Check the selected workspace.",
                )
            else:
                try:
                    response = post(
                        ref, {"name": name, "arguments": {"workspace": ref, **options}}
                    )
                    answer = response.json()
                    vocabulary.check_envelope(answer)
                    if answer["kind"] not in (name, "owner") or response.is_success != (
                        answer["error"] is None
                    ):
                        raise ValueError
                    if answer["error"] is None:
                        if answer["kind"] != name:
                            raise ValueError
                        if name in _REVIEW:
                            _check_review(name, options, answer["data"])
                        if name == "team_status":
                            _check_team_status(answer["data"])
                        if name in _IMAGES:
                            _preview(answer["data"], options, output)
                except (ValueError, TypeError, httpx.HTTPError):
                    uncertain = name in _REVIEW and name != "change_status"
                    answer = vocabulary.error_envelope(
                        name,
                        code=vocabulary.EXIT_API_UNREACHABLE,
                        reason="api_unreachable",
                        detail="The outcome is unknown. Do not repeat the change."
                        if uncertain
                        else "Read unavailable.",
                        fix="Check change_status with the original reference or review requests in Settings."
                        if uncertain
                        else "Try again later.",
                    )
            emit(answer, json_mode=runtime.json_mode)
            return answer["error"]["code"] if answer["error"] else vocabulary.EXIT_OK

        params = [
            click.Option(
                ["--workspace"],
                required=True,
                multiple=True,
                help="One connection alias or workspace reference.",
            ),
            click.Option(
                ["--json", "json_mode"],
                is_flag=True,
                multiple=name in _IMAGES,
                help="Print the versioned response envelope.",
            ),
        ]
        if name in _IMAGES:
            params.append(
                click.Option(
                    ["--output"],
                    metavar="NEW_LOCAL_FILE",
                    required=True,
                    multiple=True,
                    help="Save an available JPEG preview privately. Use a new path without symlinks. JSON contains the summary only.",
                )
            )
        for key, spec in fields.items():
            if key == "workspace":
                continue
            if spec.get("type") == "string" or "anyOf" in spec:
                params.append(
                    click.Option(
                        ["--" + key.replace("_", "-")],
                        type=click.Choice(spec["enum"]) if "enum" in spec else str,
                        multiple=True,
                        required="default" not in spec,
                        help=spec["description"],
                    )
                )
                continue
            if spec["type"] != "integer":
                raise ValueError("Unsupported owner argument type")
            maximum = (
                spec["maximum"] if "maximum" in spec else spec["exclusiveMaximum"] - 1
            )
            params.append(
                click.Option(
                    ["--" + key],
                    type=int,
                    default=spec["default"],
                    show_default=True,
                    help=f"{spec['description']} ({spec['minimum']} to {maximum}).",
                )
            )
        alias = {
            "workspace:readiness": "studio-ready",
            "workspace:settings": "studio-settings",
            "stories:history": "studio-history",
            "workspace:controls": "studio-controls",
            "workspace:insights": "studio-insights",
        }.get(scope, "studio")
        examples = {
            "change_targets": "--kind stories",
            "preview_settings": "--setting approval_ttl_minutes --value 60",
            "preview_reschedule": "--target <story-ref> --local-at 'YYYY-MM-DD HH:MM'",
            "preview_plan": "--item <library-ref> --account <account-ref> --local-at 'YYYY-MM-DD HH:MM'",
            "preview_story": "--target <queue-ref> --action skip",
            "preview_item": "--target <catalog-ref> --action hold --value YYYY-MM-DD",
            "preview_source": "--target <source-ref> --action approval --value manual",
            "preview_mix": "--target <mix-ref> --percentage 35",
            "preview_workspace": "--name 'New studio'",
            "preview_destination": "--handle example --schedule park",
            "preview_team": "--action invite --email '<member-email>'",
            "team_status": "--email '<member-email>'",
            "preview_publish": "--item <item-ref> --account <account-ref>",
            "review_image": "--change-ref <reference> --output proposed.jpg",
            "change_status": "--change-ref <reference>",
            "decline_change": "--change-ref <reference>",
            "apply_change": "--change-ref <reference>",
        }
        example = f"storydump owner {verb} --workspace {alias} --json"
        if verb in examples:
            alias = "studio-team" if scope == "team:manage" else "studio-manage"
            example = (
                f"storydump owner {verb} --workspace {alias} {examples[verb]} --json"
            )
        if scope == "team:manage":
            help_text += "\n\nThe email address may remain in shell history and chat."
        if verb == "story_preview":
            example = 'storydump owner story_preview --workspace studio-media --review-url "<review-url>" --output preview.jpg --json'
        owner.add_command(
            click.Command(
                verb,
                callback=run,
                params=params,
                help=help_text,
                epilog=f"\b\nExample\n  {example}",
            )
        )

    add("list", "tools/list", "Discover tools allowed on this connection.", {})
    for tool in tools:
        add(
            tool["name"],
            tool["name"],
            tool["description"],
            tool["inputSchema"]["properties"],
            tool["scope"],
        )
    return owner
