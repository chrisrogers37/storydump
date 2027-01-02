"""Exercise the installed parser using only the synthetic issuer and OS store."""

import json

import httpx
import pytest

from src.services.target import vocabulary
from storydump_cli.main import main
from storydump_cli.owner_catalog import INSPECTION_SCOPES, MEDIA_SCOPE
from storydump_cli.owner_client import _known_scope
from tests.owner_reads.fixture import PRIVATE, PROFILES
from tests.storydump_cli.test_owner_client import (
    client as client,
    hosted as hosted,
    installed as installed,
)

SETTINGS = "Settings → Connections"
FORGET = ("owner", "forget", "--alias", "studio", "--confirm")


@pytest.mark.parametrize(
    "flags,permissions",
    [
        (("--allow", "moderate"), {"stories:moderate"}),
        (("--allow", "plan"), {"stories:plan"}),
        (("--allow", "destinations"), {"destinations:create"}),
        (("--allow", "team"), {"team:manage"}),
        (
            ("--allow", "team", "--confirm-in", "chat"),
            {"team:manage", "changes:confirm"},
        ),
        (
            (
                "--allow",
                "plan",
                "--allow",
                "moderate",
                "--allow",
                "settings",
                "--allow",
                "reschedule",
                "--allow",
                "publishing",
                "--allow",
                "publish",
                "--allow",
                "review-media",
                "--allow",
                "media",
                "--confirm-in",
                "chat",
            ),
            {
                "stories:moderate",
                "stories:plan",
                "settings:change",
                "stories:reschedule",
                "publishing:control",
                "stories:publish",
                "stories:review-media",
                MEDIA_SCOPE,
                "changes:confirm",
            },
        ),
    ],
)
def test_management_choices_request_only_selected_permissions(
    hosted, capsys, flags, permissions
):
    hosted.run(
        capsys, "owner", "connect", "--alias", "studio", "--access", "manage", *flags
    )
    assert hosted.request["scope"] == " ".join(
        sorted(INSPECTION_SCOPES | {"changes:review"} | permissions)
    )
    (row,) = hosted.run(capsys, "owner", "profiles")["data"]["profiles"]
    assert row["status"] == "stored"
    labels = row["permissions"]
    assert ("Moderate Stories" in labels) == ("stories:moderate" in permissions)
    assert ("Plan Stories" in labels) == ("stories:plan" in permissions)
    assert ("Add handle-only destinations" in labels) == (
        "destinations:create" in permissions
    )
    assert ("Manage Team membership" in labels) == ("team:manage" in permissions)
    assert ("Confirm changes in chat" in labels) == ("changes:confirm" in permissions)
    assert hosted.requests == ["/oauth/token"]


@pytest.mark.parametrize("permission", ["moderate", "plan", "team"])
def test_permissions_need_management_and_preserve_media_boundary(
    hosted, capsys, permission
):
    args = ["owner", "connect", "--alias", "studio", "--allow", permission]
    for flags in (
        ["--access", "all-reads"],
        ["--access", "manage", "--allow", permission],
        ["--access", "manage", "--allow", "review-media"],
    ):
        hosted.run(capsys, *args, *flags, code=64)
    hosted.browser.assert_not_called()
    hosted.wire.assert_not_called()
    assert not hosted.store.entries


def test_require_exact_canonical_stored_permissions(hosted):
    base = INSPECTION_SCOPES | {"changes:review"}
    valid = base | {"stories:plan"}
    scope = " ".join(sorted(valid))
    assert _known_scope(hosted.profile, scope)
    for bad in (
        " ".join(reversed(scope.split())),
        scope + " ",
        scope + " workspace:status",
        " ".join(sorted(valid | {"unknown"})),
        " ".join(sorted(valid | {"stories:review-media"})),
        " ".join(sorted(valid - {"changes:review"})),
        " ".join(sorted(base | {"changes:confirm", "publishing:control"})),
        "stories:media stories:planned workspace:status",
    ):
        assert not _known_scope(hosted.profile, bad)


def test_offline_profiles_distinguish_local_refresh_without_contact(hosted, capsys):
    assert hosted.run(capsys, "owner", "profiles") == vocabulary.envelope(
        "owner_profiles", dict(profiles=[], live_checked=False, settings=SETTINGS)
    )
    assert not hosted.store.entries
    hosted.connect(capsys)
    hosted.selection = "gallery"
    hosted.answer = lambda pair: httpx.Response(200, json={**pair, "expires_in": 1})
    hosted.connect(capsys, "gallery", access="history")
    before = hosted.store.entries.copy()
    hosted.wire.reset_mock()
    hosted.browser.reset_mock()
    rows = [
        dict(alias="gallery", status="refresh_due", permissions=["Story history"]),
        dict(
            alias="studio",
            status="stored",
            permissions=["Planned Stories", "Workspace status"],
        ),
    ]
    assert hosted.run(capsys, "owner", "profiles") == vocabulary.envelope(
        "owner_profiles", dict(profiles=rows, live_checked=False, settings=SETTINGS)
    )
    assert main(["owner", "profiles"]) == 0
    output = capsys.readouterr().out
    assert "studio" in output and "gallery" in output and "Planned Stories" in output
    assert "storydump owner list --workspace" in output and SETTINGS in output
    assert all(value not in output for value in (*PROFILES.values(), PRIVATE))
    for (_, key), raw in before.items():
        if key != "aliases":
            _, pair = json.loads(raw)
            assert (
                pair["access_token"] not in output
                and pair["refresh_token"] not in output
            )
    assert hosted.store.entries == before
    hosted.browser.assert_not_called()
    hosted.wire.assert_not_called()


def test_token_shaped_stored_alias_is_never_displayed(hosted, capsys):
    hosted.connect(capsys)
    entries = hosted.store.entries
    key = next(k for k in entries if k[1] == "aliases")
    entries[key] = json.dumps({"sdt_" + "x" * 10: PROFILES["studio"]})
    before = entries.copy()
    error = hosted.run(capsys, "owner", "profiles", code=2)["error"]
    assert error["reason"] == "storage_unavailable" and "sdt_" not in str(error)
    assert entries == before and hosted.requests == ["/oauth/token"]


def test_forget_requires_one_exact_alias_and_explicit_confirmation(hosted, capsys):
    hosted.connect(capsys)
    before = hosted.store.entries.copy()
    for args in (
        ["--alias", "studio"],
        ["--confirm"],
        ["--alias", "studio", "--confirm", "--confirm"],
        ["--alias", "studio", "--alias", "studio", "--confirm"],
        ["--alias", "studio", "--alias", "gallery", "--confirm"],
        ["--alias", PROFILES["studio"], "--confirm"],
        ["--alias", "Studio", "--confirm"],
        ["--alias", "studio*", "--confirm"],
        ["--alias", "sdt_" + "a" * 10, "--confirm"],
    ):
        hosted.run(capsys, "owner", "forget", *args, code=64)
    hosted.run(capsys, "owner", "forget", "--alias", "stud", "--confirm", code=1)
    assert hosted.store.entries == before and hosted.requests == ["/oauth/token"]


def test_forget_removes_only_local_selection_and_never_withdraws(hosted, capsys):
    for alias in PROFILES:
        hosted.selection = alias
        hosted.connect(capsys, alias)
    entries = hosted.store.entries
    service = next(iter(entries))[0]
    other = (service, PROFILES["gallery"])
    untouched = entries[other]
    hosted.wire.reset_mock()
    assert hosted.run(capsys, *FORGET) == vocabulary.envelope(
        "owner_forget",
        dict(alias="studio", forgotten=True, remote_changed=False, settings=SETTINGS),
    )
    assert (service, PROFILES["studio"]) not in entries
    assert json.loads(entries[service, "aliases"]) == {"gallery": PROFILES["gallery"]}
    assert entries[other] == untouched
    hosted.run(capsys, *FORGET, code=1)
    for name in ("studio", PROFILES["studio"]):
        hosted.read(capsys, name, code=1)
    assert main(["owner", "forget", "--alias", "gallery", "--confirm"]) == 0
    output = capsys.readouterr().out
    assert "gallery" in output and SETTINGS in output and "unchanged" in output.lower()
    assert all(
        value not in output for value in (*PROFILES.values(), PRIVATE, hosted.refresh)
    )
    assert hosted.run(capsys, "owner", "profiles")["data"]["profiles"] == []
    hosted.wire.assert_not_called()


@pytest.mark.parametrize("fault", ["spent", "damaged", "scope", "binding", "timestamp"])
def test_damaged_profile_does_not_disable_others_or_leak_details(hosted, capsys, fault):
    for alias in PROFILES:
        hosted.selection = alias
        hosted.connect(capsys, alias)
    entries = hosted.store.entries
    key = next(k for k in entries if k[1] == PROFILES["studio"])
    issued, pair = json.loads(entries[key])
    entries[key] = {
        "spent": "null",
        "damaged": PRIVATE,
        "scope": json.dumps([issued, {**pair, "scope": PRIVATE}]),
        "binding": json.dumps([issued, {**pair, "workspace_ref": PROFILES["gallery"]}]),
        "timestamp": json.dumps([True, pair]),
    }[fault]
    before = entries.copy()
    gallery, studio = hosted.run(capsys, "owner", "profiles")["data"]["profiles"]
    assert gallery["status"] == "stored"
    assert studio == dict(alias="studio", status="unavailable", permissions=[])
    hosted.read(capsys, code=3)
    assert entries == before
    hosted.run(capsys, *FORGET)
    assert key not in entries and hosted.requests == ["/oauth/token"] * 2


@pytest.mark.parametrize("fault", ["ignored_delete", "failed_index"])
def test_local_removal_requires_verified_store_and_index(
    hosted, capsys, monkeypatch, fault
):
    hosted.connect(capsys)
    before = hosted.store.entries.copy()
    with monkeypatch.context() as patch:
        if fault == "ignored_delete":
            patch.setattr(hosted.store, "delete_password", lambda *_: None)
        else:

            def fail(*_):
                raise RuntimeError(PRIVATE)

            patch.setattr(hosted.store, "set_password", fail)
        answer = hosted.run(capsys, *FORGET, code=2)
        assert answer["error"]["reason"] == "storage_unavailable"
    if fault == "ignored_delete":
        assert hosted.store.entries == before
    else:
        (row,) = hosted.run(capsys, "owner", "profiles")["data"]["profiles"]
        assert row == dict(alias="studio", status="unavailable", permissions=[])
    hosted.run(capsys, *FORGET)
    assert hosted.requests == ["/oauth/token"]


@pytest.mark.parametrize("media", [False, True])
def test_stored_summary_profiles_remain_readable_without_expanding_access(
    hosted, capsys, media
):
    hosted.connect(capsys, access="all-reads")
    (key,) = (key for key in hosted.store.entries if key[1] != "aliases")
    issued, pair = json.loads(hosted.store.entries[key])
    pair["scope"] = " ".join(
        sorted(INSPECTION_SCOPES | ({"stories:media"} if media else set()))
    )
    hosted.store.entries[key] = json.dumps([issued, pair])
    before = hosted.store.entries.copy()
    (profile,) = hosted.run(capsys, "owner", "profiles")["data"]["profiles"]
    assert profile["status"] == "stored"
    assert len(profile["permissions"]) == len(INSPECTION_SCOPES) + int(media)
    assert hosted.read(capsys)["data"]["paused"] is False
    assert hosted.store.entries == before
