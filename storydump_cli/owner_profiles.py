"""Local CLI profiles. Only the signed-in member can withdraw remote access."""

import click

from src.services.target import vocabulary
from storydump_cli.commands import begin
from storydump_cli.output import emit
from storydump_cli.owner_catalog import TOOLS

ACTION_SCOPES = frozenset(
    tool["scope"] for tool in TOOLS if tool["name"].startswith("preview_")
)

_SETTINGS = "Settings → Connections"
_LABELS = {
    "workspace:status": "Workspace status",
    "stories:planned": "Planned Stories",
    "workspace:readiness": "Workspace readiness",
    "workspace:settings": "Workspace settings",
    "stories:history": "Story history",
    "stories:media": "Posted Story previews",
    "changes:review": "Review changes",
    "settings:change": "Change settings",
    "stories:reschedule": "Reschedule Stories",
    "stories:moderate": "Moderate Stories",
    "stories:plan": "Plan Stories",
    "mix:change": "Manage posting mix",
    "workspace:rename": "Rename workspace",
    "team:manage": "Manage Team membership",
    "destinations:create": "Add handle-only destinations",
    "workspace:insights": "Local forecast, content supply and activity",
    "workspace:controls": "Private Settings guidance",
    "library:change": "Manage library items",
    "sources:change": "Manage Drive sources and Instagram past-post rules",
    "stories:publish": "Propose publication",
    "stories:review-media": "Review proposed photos",
    "publishing:control": "Control automatic posting",
    "changes:confirm": "Confirm changes in chat",
}


def permission_labels(scope):
    granted = set(scope.split())
    labels = _LABELS.copy()
    actions = granted & (ACTION_SCOPES - {"mix:change", "stories:publish"})
    mix = {"mix:change", "publishing:control"} <= granted
    if not mix:
        labels["mix:change"] = "Inspect posting mix"
    if not (actions or mix or {"stories:publish", "stories:review-media"} <= granted):
        labels["changes:confirm"] = "No eligible changes for chat confirmation"
    return [labels[key] for key in scope.split()]


def add_profile_commands(owner, connections):
    @owner.command()
    @click.option(
        "--json", "json_mode", is_flag=True, help="Print the response envelope."
    )
    @click.pass_context
    def profiles(ctx, json_mode):
        """List aliases and permissions stored locally, offline.

        This never refreshes a credential. Use owner list --workspace ALIAS
        for live discovery. Check the connection privately in Settings →
        Connections before relying on its permissions.

        \b
        Example
          storydump owner profiles --json
        """
        runtime = begin(ctx, "owner_profiles")
        runtime.json_mode |= json_mode
        data = dict(
            profiles=connections().profiles(), live_checked=False, settings=_SETTINGS
        )
        emit(vocabulary.envelope(runtime.kind, data), json_mode=runtime.json_mode)
        return vocabulary.EXIT_OK

    @owner.command()
    @click.option(
        "--alias", multiple=True, required=True, help="One exact local alias."
    )
    @click.option(
        "--confirm",
        is_flag=True,
        multiple=True,
        required=True,
        help="Remove the alias and its credential from this device.",
    )
    @click.option(
        "--json", "json_mode", is_flag=True, help="Print the response envelope."
    )
    @click.pass_context
    def forget(ctx, alias, confirm, json_mode):
        """Remove one local CLI profile. Remote access is unchanged.

        To withdraw access, sign in privately and use Settings → Connections.
        Check the client and workspace there before removing the local copy.

        \b
        Example
          storydump owner forget --alias studio --confirm
        """
        runtime = begin(ctx, "owner_forget")
        runtime.json_mode |= json_mode
        if (
            len(alias) != 1
            or confirm != (True,)
            or any(
                ctx.get_parameter_source(key) != click.core.ParameterSource.COMMANDLINE
                for key in ("alias", "confirm")
            )
        ):
            raise click.UsageError("Supply one exact alias and confirm once.")
        connections().forget(alias[0])
        data = dict(
            alias=alias[0], forgotten=True, remote_changed=False, settings=_SETTINGS
        )
        emit(vocabulary.envelope(runtime.kind, data), json_mode=runtime.json_mode)
        return vocabulary.EXIT_OK
