"""What the CLI prints, and the two rules every line obeys.

One: the document is the envelope (``vocabulary.envelope`` /
``error_envelope``) whether it is printed as JSON or rendered for a person —
the tests run ``check_envelope`` over everything emitted, so the two modes
cannot drift apart. Two: no secret reaches a terminal or a log. A token, a
database URL or a webhook secret is redacted before printing — inside the
document for JSON, so the output stays valid JSON, and in every string a
renderer is handed for a person. Rendering is per kind; a kind without a
renderer prints its data as indented JSON rather than nothing.

The read views share one data shape — ``{"workspaces": [{"workspace_id",
"rows"}]}`` — and one frame for a person: a ``workspace <id>`` line, then
that workspace's table (``story`` and ``burst`` in sections), or the view's
own word for nothing. Id columns never wrap: an id folded over two lines
cannot be copied, so when a table is wider than the terminal the other
columns give.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from typing import Any, Callable, Mapping, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from rich.console import Console
from rich.padding import Padding
from rich.table import Table

from src.services.target.vocabulary import (
    ADMIT_SENTENCES,
    LIST_LIMIT_MAX,
    TERMINAL_STATES,
    WARNING_SENTENCES,
    describe_repeat,
    rule_label,
    write_sentence,
)

#: The three secret shapes redacted at the client.
TOKEN_PATTERN = re.compile(r"sdt_[A-Za-z0-9_-]{8,}")
DATABASE_URL_PATTERN = re.compile(r"postgres(?:ql)?(?:\+\w+)?://\S+")
WEBHOOK_SECRET_PATTERN = re.compile(r"(secret_token|token)=\S+")
#: A Telegram bot token (`<bot id>:<35 chars>`), which a Bot API URL carries.
# ... not preceded by a word character or a hyphen: the digit run inside a
# uuid (`…-0d8fd9165054:5a5a…` in a sync key) is not a token.
TELEGRAM_TOKEN_PATTERN = re.compile(r"(?<![\w-])(?:bot)?\d{5,}:[A-Za-z0-9_-]{20,}\b")

#: Wide enough that a table of ids never folds when the output is a pipe or
#: a test; a real terminal keeps its own width.
PIPE_WIDTH = 200


#: The keys of the operating details' pool block (`/api/v1/ops/health`), as
#: `PoolWatch.snapshot()` emits them (`src/services/target/unit_of_work.py`); a
#: test binds the two, because `_facts` silently skips a key the API does not
#: send, and a fixture spelled the renderer's way can never catch that.
POOL_FACTS = ("size", "checked_out", "checked_out_peak")

#: The scalar keys of the operating details' tap block, as `TapMetrics.snapshot()` emits
#: them (`src/api/routes/webhooks.py`); a test binds the two, for the same
#: reason `POOL_FACTS` has one. Neither `executed` nor `replayed` is a key at
#: the TOP level (#1360): `executed` is a real outcome but lives one level down
#: under `taps`, and `replayed` is not a tap outcome at all (`TAP_OUTCOMES`).
TAP_FACTS = ("taps_total", "answer_failed")
#: And the key of the per-outcome map nested inside that block. Named rather
#: than typed into `_tap_outcomes`, and bound by the same test, because an
#: unbound key is the #1360 shape exactly: a renderer reaching for a
#: spelling the API does not emit, with a hand-written fixture that spells it
#: the renderer's way and so can never catch it.
TAP_OUTCOMES = "taps"


def redact(text: str) -> str:
    """*text* with every token, database URL and webhook secret replaced."""
    text = TOKEN_PATTERN.sub("sdt_…", text)
    text = DATABASE_URL_PATTERN.sub("postgres://<redacted>", text)
    text = WEBHOOK_SECRET_PATTERN.sub(r"\1=<redacted>", text)
    text = TELEGRAM_TOKEN_PATTERN.sub("<bot token>", text)
    return text


def redact_document(value: Any) -> Any:
    """*value* with every string leaf (and key) redacted, structure intact."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {
            redact(key) if isinstance(key, str) else key: redact_document(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact_document(item) for item in value]
    return value


class Failure(Exception):
    """A verb's own answer that is not success — an unknown token id, no
    token stored: the four fields of an error envelope, which ``main``
    renders under the verb's kind and turns into the exit code."""

    def __init__(self, *, code: int, reason: str, detail: str, fix: str) -> None:
        super().__init__(detail)
        self.code = code
        self.reason = reason
        self.detail = detail
        self.fix = fix


def emit(document: Mapping[str, Any], *, json_mode: bool) -> None:
    """Print one envelope: a single JSON line on stdout in JSON mode (errors
    included — an agent reads one stream); for a person, the data rendered
    on stdout, or ``error:``/``fix:`` on stderr."""
    if json_mode:
        sys.stdout.write(json.dumps(redact_document(document)) + "\n")
        sys.stdout.flush()
        return
    error = document.get("error")
    if error is not None:
        sys.stderr.write(redact(f"error: {error['detail']}\nfix: {error['fix']}\n"))
        sys.stderr.flush()
        return
    renderer = RENDERERS.get(str(document.get("kind")), _render_generic)
    renderer(_console(), redact_document(document.get("data")))


def _console() -> Console:
    stream = sys.stdout
    is_tty = bool(getattr(stream, "isatty", None) and stream.isatty())
    return Console(
        file=stream,
        width=None if is_tty else PIPE_WIDTH,
        force_terminal=None if is_tty else False,
        markup=False,
        highlight=False,
        emoji=False,
    )


def _table(*columns: str) -> Table:
    table = Table(box=None, pad_edge=False, header_style="bold")
    for column in columns:
        table.add_column(column)
    return table


def _handle(value: object) -> str:
    """An Instagram handle with exactly one leading @, whatever the ledger stored."""
    text = _text(value, "?")
    return text if text.startswith("@") else "@" + text


def _text(value: Any, absent: str) -> str:
    return absent if value is None or value == "" else str(value)


def _principal_parts(data: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    principal = data if isinstance(data, dict) else {}
    token = principal.get("token") or {}
    workspaces = [
        ws for ws in principal.get("workspaces") or [] if isinstance(ws, dict)
    ]
    return (token if isinstance(token, dict) else {}), workspaces


def _render_login(console: Console, data: Any) -> None:
    token, workspaces = _principal_parts(data)
    names = ", ".join(_text(ws.get("name") or ws.get("id"), "?") for ws in workspaces)
    console.print(
        f"signed in as {_text(token.get('name'), '?')} ({_text(token.get('role'), '?')})"
        f" — workspaces: {names or 'none'}"
    )


def _render_whoami(console: Console, data: Any) -> None:
    token, workspaces = _principal_parts(data)
    principal = data if isinstance(data, dict) else {}
    console.print(f"kind       {_text(principal.get('kind'), '?')}")
    if token:
        console.print(
            f"token      {_text(token.get('name'), '?')} ({_text(token.get('role'), '?')}),"
            f" expires {_text(token.get('expires_at'), 'never')}"
        )
        if token.get("workspace_id"):
            console.print(f"workspace  {token['workspace_id']}  (service identity)")
    if principal.get("user_id"):
        console.print(f"user       {principal['user_id']}")
    console.print("workspaces")
    if not workspaces:
        console.print("  none")
        return
    table = _table("  name", "role", "id")
    for ws in workspaces:
        table.add_row(
            "  " + _text(ws.get("name"), "?"),
            _text(ws.get("role"), "?"),
            _text(ws.get("id"), "?"),
        )
    console.print(table)


def _render_tokens(console: Console, data: Any) -> None:
    rows = data.get("tokens") if isinstance(data, dict) else None
    if isinstance(data, dict) and "revoked" in data:
        revoked = data["revoked"] if isinstance(data["revoked"], dict) else {}
        console.print(f"revoked {_text(revoked.get('name') or revoked.get('id'), '?')}")
        return
    if not rows:
        console.print("no tokens")
        return
    table = _table("id", "name", "role", "expires", "last used", "revoked")
    for row in rows:
        if not isinstance(row, dict):
            table.add_row(_text(row, "?"), "?", "?", "?", "?", "?")
            continue
        table.add_row(
            _text(row.get("id"), "?"),
            _text(row.get("name"), "?"),
            _text(row.get("role"), "?"),
            _text(row.get("expires_at"), "never"),
            _text(row.get("last_used_at"), "never"),
            _text(row.get("revoked_at"), "no"),
        )
    console.print(table)


def _render_logout(console: Console, data: Any) -> None:
    console.print("signed out")
    note = data.get("note") if isinstance(data, dict) else None
    if note:
        console.print(f"note: {note}")


def _render_generic(console: Console, data: Any) -> None:
    console.print(json.dumps(data, indent=2, sort_keys=True))


# --- the read views -----------------------------------------------------------

#: A column: its header, and the row field it shows or a function of the row.
Column = tuple[str, Any]

#: Fields that are ids, or an address: never folded, whatever the width.
ID_FIELDS = frozenset(
    {
        "id",
        "intent_id",
        "binding_id",
        "posted_id",
        "waiting_id",
        "ig_account_id",
        "media_item_id",
        "actor_user_id",
        "email",
    }
)

#: What a workspace with no rows says, per view.
EMPTY: Mapping[str, str] = {
    "story": "no such story here",
    "cards": "nothing sent for it here",
    "floating": "nothing floating",
    "account": "no such account here",
    "jobs": "no jobs",
    "outbox": "outbox empty",
    "burst": "nothing in the window",
    "planned": "nothing planned",
}


def approval_label(
    intent: Mapping[str, Any], audit: Sequence[Mapping[str, Any]] = ()
) -> Any:
    """The recorded automatic rule, or a person evidenced by the returned audit.

    An older API or an audit without a user transition into approved leaves
    approval unknown, including when older audit rows have been omitted.
    """
    if "approval_rule" not in intent:
        return None
    rule = intent.get("approval_rule")
    if rule is not None:
        return rule_label(rule)
    return (
        "person"
        if any(
            event.get("to_state") == "approved"
            and event.get("from_state") != "approved"
            and event.get("actor_kind") == "user"
            for event in audit
        )
        else None
    )


STORY_FIELDS: Sequence[Column] = (
    ("state", "state"),
    ("step", "publish_step"),
    ("since", "entered_state_at"),
    ("slot", "schedule_slot_at"),
    ("cap", "cap_consumed_on"),
    ("attempts", "attempts_by_step"),
    ("account", "ig_account_id"),
    ("media", "media_item_id"),
    ("via", "published_via"),
    ("cancel", "cancel_requested"),
    ("approval", approval_label),
    ("permalink", "ig_permalink"),
    ("error", "last_error"),
)
AUDIT_COLUMNS: Sequence[Column] = (
    ("at", "at"),
    ("from", "from_state"),
    ("to", "to_state"),
    ("actor", "actor_kind"),
    ("user", "actor_user_id"),
    ("channel", "channel"),
    ("detail", "detail"),
)
OPERATION_COLUMNS: Sequence[Column] = (
    ("at", "at"),
    ("kind", "op_kind"),
    ("gen", "generation"),
    ("state", "state"),
    ("variant", "url_variant"),
    ("error", "error"),
    ("subcode", "subcode"),
    ("ms", "elapsed_ms"),
)
SENT_COLUMNS: Sequence[Column] = (
    ("at", "at"),
    ("binding", "binding_id"),
    ("kind", "kind"),
    ("state", "state"),
    ("message ref", "external_message_ref"),
    ("attempts", "attempts"),
    ("outcome", "outcome_text"),
)
CARDS_COLUMNS: Sequence[Column] = (
    ("id", "id"),
    ("created", "created_at"),
    ("binding", "binding_id"),
    ("channel", "channel"),
    ("kind", "kind"),
    ("state", "state"),
    ("message ref", "external_message_ref"),
    ("attempts", "attempts"),
    ("outcome", "outcome_text"),
    ("updated", "updated_at"),
)


def _job_of(row: Mapping[str, Any]) -> Any:
    """``ready (2)``: the job's state and its attempts."""
    state = row.get("job_state")
    if state is None:
        return None
    attempts = row.get("job_attempts")
    return f"{state} ({attempts})" if attempts is not None else str(state)


def _wait_of(row: Mapping[str, Any]) -> Any:
    """``container/2``: the last wait's class (``fetch`` or ``container``) and rung."""
    klass = row.get("last_wait_class")
    if klass is None:
        return None
    rung = row.get("last_wait_rung")
    return f"{klass}/{rung}" if rung is not None else str(klass)


FLOATING_COLUMNS: Sequence[Column] = (
    ("id", "id"),
    ("step", "publish_step"),
    ("attempts", "attempts_by_step"),
    ("cap", "cap_consumed_on"),
    ("since", "entered_state_at"),
    ("job", _job_of),
    ("run at", "job_run_at"),
    ("wait", _wait_of),
    ("waited at", "last_wait_at"),
)


def _planned_due(row: Mapping[str, Any]) -> Any:
    """When a planned story is due, in its account's zone, else the
    workspace's (the row's `tz`), as that zone is now; or as the API gave it
    where the zone is one the IANA database does not name, or the time names
    no instant."""
    at, tz = row.get("schedule_slot_at"), row.get("tz")
    try:
        instant = datetime.fromisoformat(str(at))
        if instant.tzinfo is None:
            return at
        local = instant.astimezone(ZoneInfo(str(tz)))
    except (ValueError, OSError, ZoneInfoNotFoundError):
        return at
    clock = "%H:%M:%S" if local.second else "%H:%M"
    return f"{local.strftime('%Y-%m-%d ' + clock)} {tz}"


def _planned_state(row: Mapping[str, Any]) -> Any:
    """The state, a cancel that is still landing, and why a story missed at
    its time was missed. The cancel flag is never cleared, so on a story that
    has ended it says nothing."""
    state = row.get("state")
    if row.get("cancel_requested") and state not in TERMINAL_STATES:
        return f"{state} (cancelling)"
    if row.get("miss_reason"):
        return f"{state} ({row['miss_reason']})"
    return state


def _repeat_words(rule: Any) -> Any:
    """A story's repeat rule, as the API gives it, in the CLI's words; None
    for no rule, and the rule as given when it is not one this CLI reads."""
    if not isinstance(rule, dict):
        return None
    try:
        return describe_repeat(rule)
    except (KeyError, TypeError, ValueError, IndexError):
        return rule


PLANNED_COLUMNS: Sequence[Column] = (
    ("id", "id"),
    ("due", _planned_due),
    ("account", "account_handle"),
    ("item", "file_name"),
    ("state", _planned_state),
    ("repeats", lambda row: _repeat_words(row.get("repeat"))),
    ("planned by", "scheduled_by"),
)
RECENT_COLUMNS: Sequence[Column] = (
    ("id", "id"),
    ("state", "state"),
    ("since", "entered_state_at"),
)
JOBS_COLUMNS: Sequence[Column] = (
    ("kind", "kind"),
    ("lane", "lane"),
    ("state", "state"),
    ("count", "count"),
    ("oldest run at", "oldest_run_at"),
)
SAMPLE_COLUMNS: Sequence[Column] = (
    ("id", "id"),
    ("attempts", "attempts"),
    ("run at", "run_at"),
    ("error", "error"),
)
OUTBOX_COLUMNS: Sequence[Column] = (
    ("binding", "binding_id"),
    ("channel", "channel"),
    ("ref", "external_ref"),
    ("kind", "kind"),
    ("state", "state"),
    ("count", "count"),
    ("oldest", "oldest_created_at"),
)
#: The burst's sections in the order they read, each with its columns.
BURST_SECTIONS: Sequence[tuple[str, Sequence[Column]]] = (
    (
        "tap",
        (
            ("at", "at"),
            ("story", "intent_id"),
            ("from", "from_state"),
            ("to", "to_state"),
            ("actor", "actor_kind"),
            ("channel", "channel"),
        ),
    ),
    (
        "permit",
        (
            ("at", "at"),
            ("story", "intent_id"),
            ("gen", "generation"),
            ("state", "state"),
            ("variant", "url_variant"),
            ("error", "error"),
            ("subcode", "subcode"),
            ("ms", "elapsed_ms"),
        ),
    ),
    (
        "float_wait",
        (
            ("at", "at"),
            ("story", "intent_id"),
            ("class", "wait_class"),
            ("rung", "rung"),
            ("seconds", "seconds"),
            ("next run", "next_run_at"),
        ),
    ),
    (
        "sibling",
        (
            ("at", "at"),
            ("posted", "posted_id"),
            ("waiting", "waiting_id"),
            ("class", "wait_class"),
        ),
    ),
    (
        "review",
        (
            ("at", "at"),
            ("story", "intent_id"),
            ("from", "from_state"),
            ("last error", "last_error"),
        ),
    ),
    ("outcome", (("state", "state"), ("count", "count"))),
)
MIGRATION_COLUMNS: Sequence[Column] = (
    ("version", "version"),
    ("status", "status"),
    ("applied at", "applied_at"),
    ("checksum", "checksum"),
)
RLS_COLUMNS: Sequence[Column] = (
    ("table", "table"),
    ("enabled", "enabled"),
    ("forced", "forced"),
)
DOOR_COLUMNS: Sequence[Column] = (("name", "name"), ("owner", "owner"))


def _cell(value: Any) -> str:
    """One cell: ``-`` for nothing, ``yes``/``no`` for a flag, ``k=v`` pairs
    for a mapping, compact JSON for a list."""
    if value is None or value == "":
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, dict):
        return " ".join(f"{k}={_cell(v)}" for k, v in value.items()) or "-"
    if isinstance(value, list):
        return json.dumps(value, separators=(",", ":"))
    return str(value)


def _rows_table(rows: Sequence[Mapping[str, Any]], columns: Sequence[Column]) -> Table:
    """A table that never crops: an id column keeps its width, every other
    column folds when the terminal is narrower than the table."""
    table = Table(box=None, pad_edge=False, header_style="bold")
    for header, field in columns:
        if isinstance(field, str) and field in ID_FIELDS:
            table.add_column(header, no_wrap=True)
        else:
            table.add_column(header, overflow="fold")
    for row in rows:
        table.add_row(
            *(
                _cell(field(row) if callable(field) else row.get(field))
                for _, field in columns
            )
        )
    return table


def _indented(table: Table, indent: int) -> Padding:
    return Padding(table, (0, 0, 0, indent), expand=False)


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [item for item in (value or []) if isinstance(item, dict)]


def _section(
    console: Console, title: str, rows: Any, columns: Sequence[Column], indent: int = 2
) -> None:
    console.print(" " * indent + title)
    items = _dicts(rows)
    if not items:
        console.print(" " * (indent + 2) + "none")
        return
    console.print(_indented(_rows_table(items, columns), indent + 2))


def _entries(data: Any) -> list[tuple[str, list[dict[str, Any]]]]:
    workspaces = data.get("workspaces") if isinstance(data, dict) else None
    return [
        (_text(entry.get("workspace_id"), "?"), _dicts(entry.get("rows")))
        for entry in _dicts(workspaces)
    ]


def _view(
    kind: str, render_rows: Callable[[Console, list[dict[str, Any]]], None]
) -> Callable[[Console, Any], None]:
    """The frame every workspace view shares: a header per workspace, then
    its rows or the view's word for none."""

    def render(console: Console, data: Any) -> None:
        entries = _entries(data)
        if not entries:
            console.print("no workspaces to read")
            return
        for index, (workspace_id, rows) in enumerate(entries):
            if index:
                console.print()
            console.print(f"workspace {workspace_id}")
            if not rows:
                console.print(f"  {EMPTY[kind]}")
                continue
            render_rows(console, rows)

    return render


def _table_of(
    columns: Sequence[Column],
) -> Callable[[Console, list[dict[str, Any]]], None]:
    def render_rows(console: Console, rows: list[dict[str, Any]]) -> None:
        console.print(_indented(_rows_table(rows, columns), 2))

    return render_rows


def _render_story_rows(console: Console, rows: list[dict[str, Any]]) -> None:
    for row in rows:
        intent = row.get("intent") if isinstance(row.get("intent"), dict) else {}
        console.print(f"  story {_text(intent.get('id'), '?')}")
        for label, field in STORY_FIELDS:
            if field is approval_label:
                value = approval_label(intent, _dicts(row.get("audit")))
            else:
                value = field(intent) if callable(field) else intent.get(field)
            console.print(f"    {label:<9} {_cell(value)}")
        _section(console, "audit", row.get("audit"), AUDIT_COLUMNS)
        _section(console, "operations", row.get("operations"), OPERATION_COLUMNS)
        _section(console, "outbox", row.get("cards"), SENT_COLUMNS)
        cut = [str(name) for name in row.get("truncated") or [] if name]
        if cut:
            console.print(
                f"    (at the view's bound: {', '.join(cut)} show the newest rows;"
                " older ones are omitted)"
            )


def _render_account_rows(console: Console, rows: list[dict[str, Any]]) -> None:
    for row in rows:
        today = row.get("today") if isinstance(row.get("today"), dict) else None
        used = (
            f"{_cell(today.get('count'))}/{_cell(today.get('cap_at_write'))}"
            f" on {_cell(today.get('local_date'))}"
            if today
            else "nothing yet"
        )
        console.print(f"  {_handle(row.get('handle'))}  {_text(row.get('id'), '?')}")
        console.print(f"    state     {_cell(row.get('state'))}")
        console.print(f"    cap/day   {_cell(row.get('posts_per_day'))}")
        console.print(f"    today     {used}")
        console.print(f"    tz        {_cell(row.get('tz'))}")
        console.print(f"    next slot {_cell(row.get('next_slot_at'))}")
        _section(console, "recent", row.get("recent"), RECENT_COLUMNS, indent=4)


def _render_jobs_rows(console: Console, rows: list[dict[str, Any]]) -> None:
    console.print(_indented(_rows_table(rows, JOBS_COLUMNS), 2))
    for row in rows:
        samples = _dicts(row.get("samples"))
        if samples:
            title = f"{_cell(row.get('kind'))}/{_cell(row.get('lane'))} {_cell(row.get('state'))}"
            _section(console, title, samples, SAMPLE_COLUMNS)


def _render_burst_rows(console: Console, rows: list[dict[str, Any]]) -> None:
    known = {section for section, _ in BURST_SECTIONS}
    for section, columns in BURST_SECTIONS:
        matching = [row for row in rows if row.get("section") == section]
        if matching:
            _section(console, section, matching, columns)
    for row in rows:
        if row.get("section") not in known:
            console.print("  " + json.dumps(row, sort_keys=True))


def _render_posture(console: Console, data: Any) -> None:
    posture = data if isinstance(data, dict) else {}
    role = posture.get("role") if isinstance(posture.get("role"), dict) else {}
    console.print(
        f"role {_text(role.get('user'), '?')}  bypassrls {_cell(role.get('bypassrls'))}"
    )
    # present | absent | unreadable — the ledger grant's signal, not the same as
    # an empty list of migrations
    console.print(f"ledger {_text(posture.get('ledger'), '?')}")
    _section(
        console, "migrations", posture.get("migrations"), MIGRATION_COLUMNS, indent=0
    )
    _section(console, "rls", posture.get("rls"), RLS_COLUMNS, indent=0)
    _section(console, "doors", posture.get("doors"), DOOR_COLUMNS, indent=0)


# --- the owner's waitlist and admission (#1723) ---------------------------------


def _joined(row: Mapping[str, Any]) -> str:
    """The day an address joined the waitlist (UTC); an admission made off
    the list never joined it."""
    at = row.get("joined_at")
    if not at:
        return "not on the waitlist"
    try:
        joined = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
    except ValueError:
        return str(at)
    return joined.strftime("%Y-%m-%d")


WAITLIST_COLUMNS: Sequence[Column] = (
    ("address", "email"),
    ("joined", _joined),
    ("state", "state"),
)


def _render_waitlist(console: Console, data: Any) -> None:
    """Newest first: each address, the day it joined, and where it stands."""
    rows = _dicts(data.get("rows") if isinstance(data, dict) else None)
    if not rows:
        console.print("the waitlist is empty")
        return
    console.print(_rows_table(rows, WAITLIST_COLUMNS))


def _render_admit(console: Console, data: Any) -> None:
    admission = data if isinstance(data, dict) else {}
    outcome = str(admission.get("outcome"))
    console.print(ADMIT_SENTENCES.get(outcome, outcome))


# --- the write verbs and the environment --------------------------------------


def _render_write(console: Console, data: Any) -> None:
    """One line: the CLI's sentence for the port's answer, the subject, and
    the state the story is now in when the port said."""
    write = data if isinstance(data, dict) else {}
    args = write.get("args") if isinstance(write.get("args"), dict) else {}
    result = write.get("result") if isinstance(write.get("result"), dict) else {}
    outcome = str(write.get("outcome"))
    line = write_sentence(str(write.get("command")), outcome)
    story = args.get("intent_id") or result.get("intent_id")
    if story:
        line += f" — story {story}"
    elif args.get("source_id"):
        line += f" — source {args['source_id']}"
    elif write.get("command") == "set_item_link":
        # One verb sets and clears an item's link, so say which the item has
        # now, from the answer alone: a replay carries none.
        line += f" — item {args.get('media_item_id')}"
        if outcome == "executed":
            line += f": {result.get('link_url') or 'no link'}"
    state = result.get("state") or result.get("to_state")
    if isinstance(state, str) and outcome != "replayed":
        line += f" (now {state})"
    if result.get("local_at") and result.get("tz"):
        # a planned story: when it is due, as the account's zone reads it
        line += f", due {result['local_at']} {result['tz']}"
    if result.get("repeat"):
        line += f", repeats {_repeat_words(result['repeat'])}"
    if result.get("repeat_stopped"):
        line += "; its repeat has stopped"
    console.print(line)
    overridden = result.get("overridden")
    if isinstance(overridden, list) and overridden:
        console.print(f"  scheduled over: {', '.join(str(k) for k in overridden)}")
    warnings = result.get("warnings")
    for code in warnings if isinstance(warnings, list) else []:
        console.print(f"  {WARNING_SENTENCES.get(str(code), str(code))}")


def _tap_outcomes(payload: Any) -> str:
    """The per-outcome counts, which live nested under `taps` rather than at
    the top of the block. The outcomes are `telegram_dispatch.TAP_OUTCOMES`
    (`executed` among them), so the renderer shows whatever the API counted
    instead of guessing the names."""
    source = payload if isinstance(payload, dict) else {}
    counts = source.get(TAP_OUTCOMES)
    if not isinstance(counts, dict):
        return ""
    return " · ".join(f"{name} {_cell(n)}" for name, n in sorted(counts.items()))


def _facts(payload: Any, *keys: str) -> str:
    source = payload if isinstance(payload, dict) else {}
    return " · ".join(
        f"{key} {_cell(source.get(key))}" for key in keys if key in source
    )


def _render_health(console: Console, data: Any) -> None:
    health = data if isinstance(data, dict) else {}
    api = health.get("api") if isinstance(health.get("api"), dict) else {}
    scheduling = (
        health.get("scheduling") if isinstance(health.get("scheduling"), dict) else {}
    )
    posting = health.get("posting") if isinstance(health.get("posting"), dict) else {}
    verdicts = (
        health.get("verdicts") if isinstance(health.get("verdicts"), dict) else {}
    )

    def _verdict(name: str) -> str:
        entry = verdicts.get(name) if isinstance(verdicts.get(name), dict) else {}
        return _text(entry.get("state"), "reported")

    console.print("health ok" if health.get("ok") else "health NOT OK")
    table = _table("surface", "verdict", "facts")
    pool = api.get("pool") if isinstance(api.get("pool"), dict) else {}
    webhook = api.get("webhook") if isinstance(api.get("webhook"), dict) else {}
    live = api.get("webhook_live") if isinstance(api.get("webhook_live"), dict) else {}
    table.add_row(
        "api",
        _verdict("api"),
        " · ".join(
            part
            for part in (
                _facts(
                    api,
                    "version",
                    "commit",
                    "db_role",
                    "uptime_seconds",
                    "ingress_workers",
                ),
                _facts(pool, *POOL_FACTS),
                _facts(api.get("taps"), *TAP_FACTS),
                _tap_outcomes(api.get("taps")),
                f"webhook {_cell(webhook.get('bot'))} {_cell(webhook.get('ok'))}"
                if webhook
                else "",
                f"live pending {_cell(live.get('pending_update_count'))}"
                if live
                else "",
                f"backpressure {_cell(api.get('backpressure'))}"
                if api.get("backpressure") is not None
                else "",
            )
            if part
        ),
    )
    worker = (
        scheduling.get("worker") if isinstance(scheduling.get("worker"), dict) else {}
    )
    table.add_row(
        "scheduling",
        _verdict("scheduling"),
        " · ".join(
            part
            for part in (
                _facts(scheduling, "stalled", "accounts_active", "max_lag_seconds"),
                f"worker {_facts(worker, *sorted(worker))}" if worker else "",
            )
            if part
        ),
    )
    table.add_row(
        "posting",
        _verdict("posting"),
        _facts(posting, *[k for k in posting if k != "status"]),
    )
    console.print(table)
    read = health.get("details") if isinstance(health.get("details"), dict) else {}
    if read.get("read") is False:
        console.print(
            f"operating details not read: {_text(read.get('detail'), '?')}"
            f" — {_text(read.get('fix'), '')}"
        )


DEPLOY_COLUMNS: tuple[Column, ...] = (
    ("id", "id"),
    ("status", "status"),
    ("created at", "created_at"),
    ("commit", "commit"),
    ("branch", "branch"),
    ("message", "message"),
)


def _render_deploys(console: Console, data: Any) -> None:
    deploys = data if isinstance(data, dict) else {}
    project = deploys.get("project") if isinstance(deploys.get("project"), dict) else {}
    console.print(
        f"railway {_text(deploys.get('railway_version'), '?')}"
        f"  project {_text(project.get('name'), '?')}"
        f"  environment {_text(deploys.get('environment'), '?')}"
    )
    for entry in _dicts(deploys.get("services")):
        console.print(f"service {_text(entry.get('service'), '?')}")
        rows = _dicts(entry.get("rows"))
        if rows:
            console.print(_indented(_rows_table(rows, DEPLOY_COLUMNS), 2))
        else:
            console.print("  no deployments")


def _render_webhook(console: Console, data: Any) -> None:
    report = data if isinstance(data, dict) else {}
    for check in _dicts(report.get("checks")):
        console.print(
            f"{_text(check.get('check'), '?')}: {_text(check.get('detail'), '')}"
        )
    console.print(
        f"webhook {_text(report.get('action'), '?')}:"
        f" {'ok' if report.get('ok') else 'FAILED'}"
    )


def _render_doctor(console: Console, data: Any) -> None:
    doctor = data if isinstance(data, dict) else {}
    table = _table("check", "state", "value", "fix")
    for check in _dicts(doctor.get("checks")):
        state = _text(check.get("state"), "?")
        table.add_row(
            _text(check.get("check"), "?"),
            state,
            _text(check.get("value"), "-"),
            _text(check.get("fix"), "") if state != "ok" else "",
        )
    console.print(table)
    console.print("doctor: ok" if doctor.get("ok") else "doctor: something is wrong")


def _render_planned(console: Console, data: Any) -> None:
    """The planned stories per workspace — and, where a page came back full,
    that there may be more, never a list that reads as complete."""
    _view("planned", _table_of(PLANNED_COLUMNS))(console, data)
    for entry in _dicts(data.get("workspaces") if isinstance(data, dict) else None):
        limit = entry.get("limit")
        if isinstance(limit, int) and len(_dicts(entry.get("rows"))) >= limit:
            wider = (
                f"pass --limit up to {LIST_LIMIT_MAX}"
                if limit < LIST_LIMIT_MAX
                else f"{limit} is the most one read returns"
            )
            console.print(
                f"workspace {_text(entry.get('workspace_id'), '?')}: {limit} shown,"
                f" a full page — there may be more; {wider}"
            )


def _owner_connected(console: Console, data: Any) -> None:
    console.print(
        f"Connected to {data['workspace_ref']}. Run a permitted read to verify access."
    )


def _owner_tools(console: Console, data: Any) -> None:
    for tool in data["tools"]:
        console.print(tool["name"], tool["description"], markup=False)
        if tool["name"] == "change_targets":
            scopes = tool["_meta"]["storydump.app/contract"]["permissions"]
            console.print("Granted permissions", ", ".join(scopes), markup=False)
            kinds = tool["inputSchema"]["properties"]["kind"]["enum"]
            console.print("Available targets", ", ".join(kinds), markup=False)
    if not data["tools"]:
        console.print("No reads available on this connection.")


def _owner_status(console: Console, data: Any) -> None:
    console.print("Paused" if data["paused"] else "Running")
    console.print("Dry run on" if data["dry_run"] else "Dry run off")


def _owner_planned(console: Console, data: Any) -> None:
    for row in data["stories"]:
        console.print(row["at"], row["state"])
    if not data["stories"]:
        console.print("No stories on this page.")
    _owner_continuation(console, data)


def _owner_calendar(console: Console, data: Any) -> None:
    for day in data["days"]:
        label = " (partial day)" if not day["complete"] else ""
        console.print(
            f"{day['date']} UTC{label}   {day['scheduled']} scheduled   "
            f"{day['awaiting_approval']} awaiting approval"
        )
    if not data["days"]:
        console.print("No planned days on this page.")
    _owner_continuation(console, data)


def _owner_reviews(console: Console, data: Any) -> None:
    console.print(data["explanation"])
    if data["total"] is not None:
        console.print(f"Planned Stories awaiting approval: {data['total']}")
    for slot in data["slots"]:
        console.print(slot)
    if not data["slots"] and data["total"] != 0:
        console.print("No review times on this page.")
    _owner_continuation(console, data)


def _owner_continuation(console: Console, data: Any) -> None:
    if data["next_offset"] is not None:
        console.print(f"Next page with --offset {data['next_offset']}")
    if data["truncated"]:
        console.print("More planned Stories exist beyond the read limit.")


def _owner_setup(console: Console, data: Any) -> None:
    console.print(
        f"Account setup   {data['ready']} ready   {data['incomplete']} incomplete   "
        f"{data['unknown']} unknown"
    )
    for remedy in data["remedies"]:
        console.print(remedy)


def _owner_accounts(console: Console, data: Any) -> None:
    console.print(
        f"Accounts   {data['total']} total   {data['connected']} connected   "
        f"{data['inactive']} inactive"
    )
    console.print(
        f"Need to connect   {data['needs_connection']}   "
        f"Need to reconnect   {data['needs_reconnect']}"
    )
    _owner_setup(console, data)


def _owner_sources(console: Console, data: Any) -> None:
    console.print(
        f"Sources   {data['total']} total   {data['enabled']} enabled   "
        f"{data['off']} off   {data['paused']} paused"
    )
    console.print(
        f"{data['errors']} with errors   {data['unobserved']} unobserved   "
        f"{data['stale']} stale   {data['unavailable']} unavailable"
    )
    console.print(f"Sources with partial coverage   {data['partial_coverage']}")
    console.print(
        f"Observed Instagram posts   {_text(data['observed_posts'], 'unknown')}"
    )
    for remedy in data["remedies"]:
        console.print(remedy)


def _owner_readiness(console: Console, data: Any) -> None:
    console.print(f"Workspace setup   {data['state']}")
    console.print(
        f"Active accounts   {data['active']}   "
        f"Accounts with partial coverage   {data['partial_coverage']}"
    )
    _owner_setup(console, data)
    console.print("Setup checks do not predict publishing.")


def _owner_settings(console: Console, data: Any) -> None:
    console.print(
        f"Workspace defaults   {data['timezone']}   {data['posts_per_day']} posts/day"
    )
    console.print(
        f"Posting hours   {data['posting_hours_start']:02}:00 to {data['posting_hours_end']:02}:00"
    )
    console.print("Account settings can override these defaults.")
    _owner_status(console, data)
    console.print(
        "API publishing on" if data["api_publishing_enabled"] else "API publishing off"
    )
    console.print("Approval mode", data["approval_mode"])
    for label, key, unit in (
        ("Approval timeout", "approval_ttl_minutes", "minutes"),
        ("Repost delay", "repost_ttl_days", "days"),
        ("Skip delay", "skip_ttl_days", "days"),
    ):
        period = data[key]
        source = " (inherited)" if period["inherited"] else ""
        console.print(f"{label}   {period['value']} {unit}{source}")


def _owner_history(console: Console, data: Any) -> None:
    if not data["stories"]:
        console.print("No Stories on this page.")
    for row in data["stories"]:
        console.print(f"{row['state_since']}   {row['state']}   {row['evidence']}")
        console.print(f"  {row['origin']} slot   {row['scheduled_at']}")
        if row.get("review_url"):
            console.print(row["review_url"], markup=False, soft_wrap=True)
    if data["next_offset"] is not None:
        console.print(f"Next page with --offset {data['next_offset']}")
    if data["truncated"]:
        console.print("Older entries exist beyond the read limit.")


def _owner_preview(console: Console, data: Any) -> None:
    if data["status"] == "attached":
        console.print("Saved a JPEG preview of the provider image or video thumbnail.")
    else:
        console.print("Preview unavailable. No file was saved.")
    console.print("The original file and posted caption are not included.")
    console.print("Sign in to review this Story in your browser.")
    console.print(data["review_url"], markup=False, soft_wrap=True)


def _owner_review_image(console: Console, data: Any) -> None:
    console.print("Change reference", data["change_ref"], markup=False)
    if data["status"] == "attached":
        console.print(
            "Saved a private preview. Review the photo and destination before deciding."
        )
        console.print(
            "Photo review code", data["review_code"], markup=False, soft_wrap=True
        )
    else:
        console.print(
            "Photo unavailable. No file was saved. Check the request in Settings."
        )


def _owner_forecast(console: Console, data: Any) -> None:
    console.print(
        data["from_date"],
        "through",
        data["through_date"],
        data["timezone"],
        markup=False,
    )
    for slot in data["slots"]:
        console.print(
            slot["local_at"],
            slot["account"] or "Account unavailable",
            slot["kind"].replace("_", " "),
            markup=False,
        )
    if not data["slots"]:
        console.print("No slots on this page.")
    if data["next_offset"] is not None:
        console.print(f"Next page with --offset {data['next_offset']}")
    if data["truncated"]:
        console.print("Additional slots exist beyond the forecast limit.")


def _owner_runway(console: Console, data: Any) -> None:
    for row in data["accounts"]:
        days = row["days_left"]
        estimate = (
            "No estimate while inactive or paused"
            if days is None
            else f"{days} whole days"
        )
        console.print(
            row["account"] or "Account unavailable",
            estimate + (" (low)" if row["low"] else ""),
            f"at {row['posts_per_day']} per day. {row['candidates']} candidates, {row['verified_ready']} verified ready.",
            markup=False,
        )
    if not data["accounts"]:
        console.print("No accounts on this page.")
    if data["next_offset"] is not None:
        console.print(f"Next page with --offset {data['next_offset']}")
    if data["truncated"]:
        console.print("Additional accounts exist beyond the list limit.")


def _owner_activity(console: Console, data: Any) -> None:
    console.print("Daily records in", data["timezone"], markup=False)
    for row in data["days"]:
        console.print(
            row["date"],
            row["recorded_posts"],
            "recorded posts,",
            row["dry_runs"],
            "dry runs",
        )
    for key in (
        "provider_confirmed",
        "member_reported",
        "unverified",
        "failed",
        "skipped",
        "rejected",
    ):
        console.print(key.replace("_", " ").capitalize(), data[key])


def _owner_controls(console: Console, data: Any) -> None:
    console.print(data["status"], markup=False)
    console.print(data["next_step"], markup=False)
    console.print(data["settings_url"], markup=False, soft_wrap=True)


def _owner_profiles(console: Console, data: Any) -> None:
    if not data["profiles"]:
        console.print("No owner connections stored locally.")
    for profile in data["profiles"]:
        console.print(
            profile["alias"], profile["status"].replace("_", " "), markup=False
        )
        if profile["permissions"]:
            console.print(", ".join(profile["permissions"]), markup=False)
    console.print(
        "These are local records. For live access use storydump owner list --workspace ALIAS.",
        soft_wrap=True,
    )
    console.print("Manage hosted access in", data["settings"], markup=False)


def _owner_forget(console: Console, data: Any) -> None:
    console.print(
        "Forgot",
        data["alias"],
        "on this device. Hosted access is unchanged.",
        markup=False,
    )
    console.print("To revoke access, visit", data["settings"], markup=False)


def _owner_targets(console: Console, data: Any) -> None:
    if not data["items"]:
        console.print("No eligible targets on this page.")
    for item in data["items"]:
        console.print(item["label"], item["summary"], markup=False)
        console.print(item["target"], markup=False)
    if data["next_offset"] is not None:
        console.print(f"Next page with --offset {data['next_offset']}")
    if data["truncated"]:
        console.print("Additional targets exist beyond the selection limit.")


def _owner_team_status(console: Console, data: Any) -> None:
    console.print("Membership", data["membership"], markup=False)
    console.print("Latest invitation", data["invitation"], markup=False)
    attempt = data["email_delivery"].replace("_", " ")
    console.print("Initial email attempt for that invitation", attempt, markup=False)
    if data["email_delivery"] == "sent":
        console.print(
            "Handed to the email provider. This does not confirm mailbox delivery "
            "or acceptance of the invitation."
        )


def _owner_review(console: Console, data: Any) -> None:
    console.print(data["state"], data["target"], markup=False)
    console.print("Before", data["before"], markup=False)
    console.print("After", data["after"], markup=False)
    console.print(data["effects"], markup=False)
    publication = data["operation"] == "preview_publish"
    if data["publishing"] and not publication:
        console.print("This change can affect automatic posting.")
    console.print("Change reference", data["change_ref"], markup=False)
    if data["state"] == "pending":
        console.print("Expires", data["expires_at"], markup=False)
        if publication and data["confirmation"] == "chat":
            console.print(
                "Use review_image to inspect the exact proposed photo before you decide."
            )
        console.print(
            "Review this request in Settings → Connections."
            if data["confirmation"] == "browser"
            else "Wait for the owner to approve or decline this exact change."
        )
    elif data["state"] == "queued":
        console.print(
            "Request queued. Publication remains unconfirmed. Check the outcome before taking further action."
        )
        console.print(data["review_url"], markup=False, soft_wrap=True)
    elif data["state"] == "requested":
        console.print("Request recorded. Check the final outcome separately.")
    elif data["state"] == "verified" and data["operation"] == "preview_team":
        console.print(
            "Team action recorded. Use team_status to check membership, the latest "
            "invitation and its initial email attempt."
        )
    elif data["state"] != "verified":
        console.print("This proposal was not applied.")


RENDERERS: Mapping[str, Callable[[Console, Any], None]] = {
    "change_targets": _owner_targets,
    "preview_settings": _owner_review,
    "preview_reschedule": _owner_review,
    "preview_plan": _owner_review,
    "preview_workspace": _owner_review,
    "preview_destination": _owner_review,
    "preview_team": _owner_review,
    "team_status": _owner_team_status,
    "preview_mix": _owner_review,
    "forecast": _owner_forecast,
    "activity": _owner_activity,
    "runway": _owner_runway,
    "workspace_controls": _owner_controls,
    "preview_item": _owner_review,
    "preview_source": _owner_review,
    "preview_story": _owner_review,
    "owner_profiles": _owner_profiles,
    "owner_forget": _owner_forget,
    "preview_publish": _owner_review,
    "review_image": _owner_review_image,
    "change_status": _owner_review,
    "apply_change": _owner_review,
    "decline_change": _owner_review,
    "owner": _owner_connected,
    "tools/list": _owner_tools,
    "workspace_status": _owner_status,
    "planned_stories": _owner_planned,
    "planning_calendar": _owner_calendar,
    "planned_reviews": _owner_reviews,
    "account_summary": _owner_accounts,
    "source_summary": _owner_sources,
    "workspace_readiness": _owner_readiness,
    "workspace_settings": _owner_settings,
    "story_history": _owner_history,
    "story_preview": _owner_preview,
    "approve": _render_write,
    "skip": _render_write,
    "reject": _render_write,
    "posted": _render_write,
    "cancel": _render_write,
    "resolve": _render_write,
    "pause": _render_write,
    "resume": _render_write,
    "sync": _render_write,
    "schedule": _render_write,
    "reschedule": _render_write,
    "link": _render_write,
    "admit": _render_admit,
    "health": _render_health,
    "deploys": _render_deploys,
    "webhook": _render_webhook,
    "doctor": _render_doctor,
    "login": _render_login,
    "whoami": _render_whoami,
    "tokens": _render_tokens,
    "logout": _render_logout,
    "story": _view("story", _render_story_rows),
    "cards": _view("cards", _table_of(CARDS_COLUMNS)),
    "floating": _view("floating", _table_of(FLOATING_COLUMNS)),
    "account": _view("account", _render_account_rows),
    "jobs": _view("jobs", _render_jobs_rows),
    "outbox": _view("outbox", _table_of(OUTBOX_COLUMNS)),
    "burst": _view("burst", _render_burst_rows),
    "planned": _render_planned,
    "posture": _render_posture,
    "waitlist": _render_waitlist,
}
