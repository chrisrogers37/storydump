"""Build the isolated owner group from trusted operation descriptors.

No registration or token lookup here. The caller supplies exact profile aliases
and a dedicated HTTP client, never Runtime.token() or a caller-specified URL.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime

import click
import httpx

from src.services.target import vocabulary
from storydump_cli.commands import begin
from storydump_cli.output import emit
from storydump_cli.owner_catalog import REVIEW_FIELDS

_REVIEW = {
    "preview_settings",
    "preview_reschedule",
    "apply_change",
    "decline_change",
    "change_status",
}


def _check_review(name, options, data):
    """Only render a receipt for the requested change and known wire shape."""
    if not isinstance(data, dict) or data.keys() != REVIEW_FIELDS.keys():
        raise ValueError
    for key, spec in REVIEW_FIELDS.items():
        value = data[key]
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
    datetime.fromisoformat(data["expires_at"])
    if "change_ref" in options and options["change_ref"] != data["change_ref"]:
        raise ValueError
    if name.startswith("preview_") and data["operation"] != name:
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

        A new management connection can request reviewed changes. Show the
        full preview. Wait for an explicit decision about that change before
        applying. Browser decisions happen in Settings. After an interrupted
        reply check change_status before taking any further action.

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
                        raise click.UsageError("Supply each change argument only once.")
                    if value:
                        options[key] = value[0]
                    else:
                        del options[key]
            runtime = begin(click.get_current_context(), name)
            runtime.json_mode |= json_mode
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
                except (ValueError, TypeError, httpx.HTTPError):
                    uncertain = name in {
                        "apply_change",
                        "decline_change",
                        "preview_settings",
                        "preview_reschedule",
                    }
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
                help="Print the versioned response envelope.",
            ),
        ]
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
        }.get(scope, "studio")
        examples = {
            "change_targets": "--kind stories",
            "preview_settings": "--setting approval_ttl_minutes --value 60",
            "preview_reschedule": "--target <story-ref> --local-at 'YYYY-MM-DD HH:MM'",
            "change_status": "--change-ref <reference>",
            "decline_change": "--change-ref <reference>",
            "apply_change": "--change-ref <reference>",
        }
        example = f"storydump owner {verb} --workspace {alias} --json"
        if verb in examples:
            example = f"storydump owner {verb} --workspace studio-manage {examples[verb]} --json"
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
