"""`refusal_evidence` — what a refused fetch keeps of the provider's answer.

The module reduces a refusal to a small JSON object a private record may hold:
provider text without the token or any link, a signed link as its host and
expiry, a Graph request as its path. These tests pin each function's redaction
and bounds on its own; `test_instagram_past_posts_adapter.py` pins what each
kind of refusal records through the adapter.

`plain` is the other direction: the one sentence a story's review card and its
park notice say of a refusal, from the facts the record holds. Its sentences are
pinned whole, one per kind of fetch refusal and per local-validation check, with
the park notice built from them.
"""

from __future__ import annotations

import json
import traceback

import pytest

from src.services.target import (
    instagram_preparation,
    instagram_publish,
    media_validation,
    refusal_evidence,
)
from tests.src.services.target.conftest import SIGNED, SIGNED_PARTS

SECRET = "EAAB-fake-secret-value"


# --- the record's shape --------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "refusal,gone",
    [
        ({"v": 1, "kind": "graph_error", "code": 100, "error_subcode": 33}, True),
        ({"v": 1, "kind": "graph_error", "code": 100, "error_subcode": None}, False),
        ({"v": 1, "kind": "graph_error", "code": 190, "error_subcode": 33}, False),
        ({"v": 1, "kind": "cdn_refused", "code": 100, "error_subcode": 33}, False),
        (None, False),
    ],
    ids=["does-not-exist", "code-100-alone", "another-code", "not-graph", "none"],
)
def test_only_graphs_does_not_exist_proves_a_post_gone(refusal, gone):
    assert refusal_evidence.proves_gone(refusal) is gone


def test_evidence_is_the_version_the_kind_and_the_facts():
    """A refusal's evidence is the version, the kind and the facts, and survives a
    JSON round trip unchanged."""
    built = refusal_evidence.evidence("cdn_refused", statuses=[403, 404], host="h")
    assert built == {
        "v": 1,
        "kind": "cdn_refused",
        "statuses": [403, 404],
        "host": "h",
    }
    assert refusal_evidence.VERSION == 1
    assert json.loads(json.dumps(built)) == built


# --- attach and of -------------------------------------------------------------


@pytest.mark.unit
def test_attach_returns_the_error_it_was_given_with_the_evidence_on_it():
    """`raise attach(error, facts)` raises the very error, evidence readable by `of`."""
    facts = refusal_evidence.evidence("identity_mismatch", id_matches=False)
    error = RuntimeError("constant message")
    assert refusal_evidence.attach(error, facts) is error
    assert refusal_evidence.of(error) is facts


@pytest.mark.unit
def test_attached_evidence_rides_a_raise_and_leaves_the_message_alone():
    """The evidence survives the raise; the error's message and args stay constant."""
    facts = refusal_evidence.evidence("graph_error", message="provider text")
    with pytest.raises(RuntimeError) as caught:
        raise refusal_evidence.attach(RuntimeError("constant message"), facts)
    assert refusal_evidence.of(caught.value) is facts
    assert str(caught.value) == "constant message"
    assert caught.value.args == ("constant message",)


@pytest.mark.unit
def test_attached_evidence_never_reaches_a_log_line_or_traceback():
    """What an error renders as (str, repr, a formatted traceback) omits its evidence."""
    facts = refusal_evidence.evidence("graph_error", message="PROVIDER-TEXT")
    with pytest.raises(RuntimeError) as caught:
        raise refusal_evidence.attach(RuntimeError("constant message"), facts)
    error = caught.value
    rendered = "".join(
        traceback.format_exception(type(error), error, error.__traceback__)
    )
    assert "constant message" in rendered  # the traceback did render
    for shown in (str(error), repr(error), rendered):
        assert "PROVIDER-TEXT" not in shown


@pytest.mark.unit
def test_of_an_error_without_evidence_is_none():
    """A plain exception carries no evidence, and `of` says so with None."""
    assert refusal_evidence.of(ValueError("plain")) is None


@pytest.mark.unit
@pytest.mark.parametrize(
    "value",
    [None, "text", ["kind"], ("v", 1), 7],
    ids=["none", "text", "list", "tuple", "number"],
)
def test_of_ignores_an_evidence_attribute_that_is_not_a_dict(value):
    """Only a dict is evidence: any other `evidence` attribute reads as none."""
    error = RuntimeError("plain")
    error.evidence = value
    assert refusal_evidence.of(error) is None


@pytest.mark.unit
def test_of_hands_back_an_empty_dict_rather_than_none():
    """An empty dict is still evidence: `of` checks the type, not the truth."""
    error = refusal_evidence.attach(RuntimeError("plain"), {})
    assert refusal_evidence.of(error) == {}


# --- latched -------------------------------------------------------------------

#: A slide's capture once a refused fetch parked it.
PARKED = {
    "state": "validation_pending",
    "reason": "asset_unavailable",
    "attempt": 8,
    "refusal": refusal_evidence.evidence("cdn_refused", statuses=[404, 404]),
}


#: A slide's capture once a local check judged its file unsupported: the
#: capture's reason is the check that decided it.
JUDGED = {
    "state": "unsupported",
    "reason": "duration",
    "refusal": refusal_evidence.evidence(
        "local_validation",
        state="unsupported",
        check="duration",
        measured={"seconds": 2.5},
    ),
}


@pytest.mark.unit
def test_a_parked_slide_keeps_the_refusal_that_parked_it():
    assert refusal_evidence.latched(PARKED) == PARKED["refusal"]


@pytest.mark.unit
def test_a_slide_judged_unsupported_keeps_the_check_that_judged_it():
    """A local check's verdict latches the slide too, so a later park says the
    check, not only that the media is one stories do not take."""
    assert refusal_evidence.latched(JUDGED) == JUDGED["refusal"]


@pytest.mark.unit
@pytest.mark.parametrize(
    "reason,capture",
    [("asset_unavailable", PARKED), ("unsupported", JUDGED)],
    ids=["fetch-refused", "judged-unsupported"],
)
def test_a_story_meeting_a_latched_slide_carries_the_refusal_that_latched_it(
    reason, capture
):
    """The pending for a story whose verdict meets a parked slide carries the
    refusal that parked the slide, a refused fetch's or a local check's, so its
    park says why."""
    pending = instagram_preparation._unsuitable(
        {"reason": reason}, {"current_capture": capture}
    )
    assert pending.reason == reason
    assert refusal_evidence.of(pending) == capture["refusal"]


@pytest.mark.unit
@pytest.mark.parametrize(
    "capture",
    [
        {**JUDGED, "state": "validation_pending"},
        {**JUDGED, "refusal": PARKED["refusal"]},
    ],
    ids=["not-unsupported", "not-a-local-check"],
)
def test_only_a_local_checks_unsupported_verdict_is_its_latch(capture):
    """A pending check latches nothing, and an unsupported capture keeps only a
    local check's refusal as the one that judged it."""
    assert refusal_evidence.latched(capture) is None


@pytest.mark.unit
@pytest.mark.parametrize(
    "capture",
    [
        {**PARKED, "reason": "download_pending"},
        {**PARKED, "refusal": "text"},
        {key: value for key, value in PARKED.items() if key != "refusal"},
        None,
        "asset_unavailable",
    ],
    ids=["a-try-still-waiting", "not-evidence", "no-refusal", "no-capture", "text"],
)
def test_anything_but_a_parked_slide_has_no_latched_refusal(capture):
    """Only a capture the refusal parked says why the slide is parked."""
    assert refusal_evidence.latched(capture) is None


# --- graph_path ----------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "url,path",
    [
        (
            "https://graph.instagram.com/v26.0/17890000000000003",
            "/v26.0/17890000000000003",
        ),
        (
            "https://graph.instagram.com/v26.0/17890000000000003"
            "?fields=id%2Cowner&access_token=FAKE-TOKEN",
            "/v26.0/17890000000000003",
        ),
        (
            "https://graph.instagram.com/v26.0/17890000000000003/children"
            "?limit=20#frag",
            "/v26.0/17890000000000003/children",
        ),
        ("https://graph.instagram.com", ""),
    ],
    ids=["bare", "query", "fragment", "no-path"],
)
def test_graph_path_is_the_path_and_never_the_query(url, path):
    """A request URL reduces to its path: no host, no query, no fragment."""
    assert refusal_evidence.graph_path(url) == path


@pytest.mark.unit
def test_graph_path_of_an_unparseable_url_is_empty_and_echoes_nothing():
    """A URL the parser refuses yields an empty path, not the text it was given."""
    url = "https://[unclosed/v26.0/1?access_token=FAKE-TOKEN"
    assert refusal_evidence.graph_path(url) == ""


# --- link_evidence -------------------------------------------------------------


@pytest.mark.unit
def test_link_evidence_keeps_the_host_and_the_expiry_only():
    """A signed link keeps its host and `oe` value: no credentials, port, path,
    signature or other parameter survives in the dict or its JSON."""
    kept = refusal_evidence.link_evidence(SIGNED)
    assert kept == {"host": "scontent-test.fbcdn.net", "expiry": "6A1B2C3D"}
    encoded = json.dumps(kept)
    for dropped in SIGNED_PARTS:
        assert dropped not in encoded


@pytest.mark.unit
@pytest.mark.parametrize(
    "url",
    [
        "https://scontent-test.fbcdn.net/a.jpg?stp=dst-jpg",
        "https://scontent-test.fbcdn.net/a.jpg",
        "https://scontent-test.fbcdn.net/a.jpg?oe=",
    ],
    ids=["other-parameters", "no-query", "blank-expiry"],
)
def test_a_link_without_an_expiry_has_its_host_and_no_expiry(url):
    """No usable `oe` value is a None expiry, never a guessed one."""
    assert refusal_evidence.link_evidence(url) == {
        "host": "scontent-test.fbcdn.net",
        "expiry": None,
    }


@pytest.mark.unit
@pytest.mark.parametrize(
    "value",
    [
        None,
        12345,
        ["https://scontent-test.fbcdn.net/a.jpg?oe=1"],
        "",
        "not a link",
        "https://[unclosed/x?oe=1",
    ],
    ids=["none", "number", "list", "empty", "words", "unparseable"],
)
def test_link_evidence_of_garbage_is_empty(value):
    """Anything that is not a parseable link has no host and no expiry."""
    assert refusal_evidence.link_evidence(value) == {"host": None, "expiry": None}


@pytest.mark.unit
def test_link_evidence_is_bounded():
    """A long host and a long `oe` value are cut, so a link cannot smuggle a
    long string into the record through either field."""
    host = "a" * (refusal_evidence.FIELD_LIMIT + 50) + ".fbcdn.net"
    kept = refusal_evidence.link_evidence(f"https://{host}/x.jpg?oe={'9' * 500}")
    assert kept["host"] == host[: refusal_evidence.FIELD_LIMIT]
    assert 0 < len(kept["expiry"]) < 500


# --- scrub_text ----------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "text,secrets,scrubbed",
    [
        (
            "Cannot parse access token FAKE-TOKEN-1",
            ("FAKE-TOKEN-1",),
            "Cannot parse access token <token>",
        ),
        ("FAKE-TOKEN-1 then FAKE-TOKEN-1", ("FAKE-TOKEN-1",), "<token> then <token>"),
        (
            "a FAKE-TOKEN-1 b FAKE-TOKEN-2",
            ("FAKE-TOKEN-1", "FAKE-TOKEN-2"),
            "a <token> b <token>",
        ),
        ("key EAAB.fake+secret(1) end", ("EAAB.fake+secret(1)",), "key <token> end"),
    ],
    ids=["once", "repeated", "several", "literal-not-a-pattern"],
)
def test_scrub_text_removes_the_given_secret_wherever_it_appears(
    text, secrets, scrubbed
):
    """Each given secret is replaced, every time, as literal text."""
    assert refusal_evidence.scrub_text(text, secrets=secrets) == scrubbed


@pytest.mark.unit
def test_scrub_text_ignores_an_empty_secret():
    """An unset token (empty or None) scrubs nothing, rather than every gap."""
    assert refusal_evidence.scrub_text("plain text", secrets=("", None)) == "plain text"


@pytest.mark.unit
@pytest.mark.parametrize(
    "text,scrubbed",
    [
        (
            "GET /me?fields=id&access_token=IGQ-fake-value&limit=1 failed",
            "GET /me?fields=id&access_token=<token>&limit=1 failed",
        ),
        (
            "ACCESS_TOKEN=abc123 and Access_Token=def456",
            "access_token=<token> and access_token=<token>",
        ),
        ("access_token=IGQ-fake-value", "access_token=<token>"),
    ],
    ids=["in-a-query", "any-case", "alone"],
)
def test_scrub_text_removes_the_value_of_any_token_parameter(text, scrubbed):
    """A token parameter loses its value whether or not the token was given."""
    assert refusal_evidence.scrub_text(text) == scrubbed


@pytest.mark.unit
@pytest.mark.parametrize(
    "text,scrubbed",
    [
        (
            "see https://scontent-test.cdninstagram.com/v/t51/x.jpg"
            "?oh=00_signature-value&oe=6A1B2C3D now",
            "see <link scontent-test.cdninstagram.com> now",
        ),
        (
            "a http://graph.instagram.com/v26.0/1?fields=id b "
            "HTTPS://Scontent-Test.fbcdn.net/y c",
            "a <link graph.instagram.com> b <link scontent-test.fbcdn.net> c",
        ),
        ("go to https://[unclosed/x?oe=1 now", "go to <link unknown> now"),
        (
            "https://graph.instagram.com/v26.0/1?fields=id&access_token=FAKE-TOKEN-1",
            "<link graph.instagram.com>",
        ),
    ],
    ids=["signed-link", "several-links", "no-host", "token-parameter-in-a-link"],
)
def test_scrub_text_replaces_every_link_with_its_host(text, scrubbed):
    """A link becomes `<link host>`: where it pointed, never what would open it."""
    assert refusal_evidence.scrub_text(text) == scrubbed


@pytest.mark.unit
@pytest.mark.parametrize(
    "text,scrubbed",
    [
        (
            "next=https%3A%2F%2Fgraph.instagram.com%2Fme%3Faccess_token%3DFAKE-TOKEN-1"
            "%26fields%3Did",
            "next=https%3A%2F%2Fgraph.instagram.com%2Fme%3Faccess_token%3D<token>"
            "%26fields%3Did",
        ),
        ("access_token%3dFAKE-TOKEN-1 end", "access_token%3d<token> end"),
    ],
    ids=["in-an-encoded-link", "lower-case-escape"],
)
def test_scrub_text_removes_a_percent_encoded_token_parameter(text, scrubbed):
    assert refusal_evidence.scrub_text(text) == scrubbed


@pytest.mark.unit
@pytest.mark.parametrize(
    "text,scrubbed",
    [
        (
            '{"access_token": "FAKE-TOKEN-1", "token_type": "bearer"}',
            '{"access_token": "<token>", "token_type": "bearer"}',
        ),
        ('{"access_token":"FAKE-TOKEN-1"}', '{"access_token":"<token>"}'),
        ("{'access_token': 'FAKE-TOKEN-1'}", "{'access_token': '<token>'}"),
        (
            "/me?a=1\\u0026access_token\\u003dFAKE-TOKEN-1\\u0026b=2",
            "/me?a=1\\u0026access_token\\u003d<token>\\u0026b=2",
        ),
    ],
    ids=["json-key", "json-key-no-spaces", "quoted-key", "json-escaped-sign"],
)
def test_scrub_text_removes_a_token_written_as_a_quoted_key(text, scrubbed):
    assert refusal_evidence.scrub_text(text) == scrubbed


@pytest.mark.unit
@pytest.mark.parametrize(
    "text", ["access_token = FAKE-TOKEN-1 end", "access_token =FAKE-TOKEN-1 end"]
)
def test_scrub_text_removes_a_token_parameter_with_spaces_around_its_sign(text):
    scrubbed = refusal_evidence.scrub_text(text)
    assert "FAKE-TOKEN-1" not in scrubbed and scrubbed.endswith("<token> end")


@pytest.mark.unit
@pytest.mark.parametrize(
    "text,scrubbed",
    [
        ("Authorization: Bearer FAKE-TOKEN-1", "Authorization: Bearer <token>"),
        ('"authorization": "bearer FAKE-TOKEN-1"', '"authorization": "bearer <token>"'),
        ("the bearer of the news", "the bearer of the news"),
    ],
    ids=["header", "quoted-header", "prose-is-left-alone"],
)
def test_scrub_text_removes_a_bearer_credential(text, scrubbed):
    assert refusal_evidence.scrub_text(text) == scrubbed


@pytest.mark.unit
@pytest.mark.parametrize(
    "mark",
    [
        pytest.param("\u200b", id="zero-width-space"),
        pytest.param("\u200c", id="non-joiner"),
        pytest.param("\u200d", id="joiner"),
        pytest.param("\u2060", id="word-joiner"),
        pytest.param("\ufeff", id="byte-order-mark"),
        pytest.param("\n", id="newline"),
        pytest.param("\r", id="carriage-return"),
        pytest.param("\t", id="tab"),
        pytest.param("\x1b", id="escape"),
        pytest.param("\x85", id="next-line"),
    ],
)
def test_scrub_text_removes_a_secret_split_by_a_character_it_drops(mark):
    text = f"token {SECRET[:4]}{mark}{SECRET[4:]} seen"
    assert refusal_evidence.scrub_text(text, secrets=(SECRET,)) == "token <token> seen"


@pytest.mark.unit
@pytest.mark.parametrize(
    "written",
    ["123%7CFAKE%2FTOKEN%2B1", "123%7cFAKE%2fTOKEN%2b1"],
    ids=["upper-case-escapes", "lower-case-escapes"],
)
def test_scrub_text_removes_a_percent_encoded_secret(written):
    scrubbed = refusal_evidence.scrub_text(
        f"x={written}&y=1", secrets=("123|FAKE/TOKEN+1",)
    )
    assert scrubbed == "x=<token>&y=1"


@pytest.mark.unit
def test_a_plus_encoded_secret_with_a_space_is_removed():
    scrubbed = refusal_evidence.scrub_text(
        "x=FAKE+TOKEN%2F1&y=1", secrets=("FAKE TOKEN/1",)
    )
    assert scrubbed == "x=<token>&y=1"


@pytest.mark.unit
@pytest.mark.parametrize(
    "text,scrubbed",
    [
        (
            "media at scontent-test.cdninstagram.com/v/t51/x.jpg"
            "?oh=00_signature-value&oe=6A1B2C3D failed",
            "media at <link scontent-test.cdninstagram.com> failed",
        ),
        (
            "fetch //Scontent-Test.fbcdn.net/v/y.mp4?oh=00_signature-value now",
            "fetch <link scontent-test.fbcdn.net> now",
        ),
        (
            "res.example/image/authenticated/s--AbC12_-x--/v1/f.jpg",
            "<link res.example>",
        ),
        ("write to someone@example.com today", "write to someone@example.com today"),
        ("Graph v26.0/1 refused it", "Graph v26.0/1 refused it"),
    ],
    ids=[
        "host-and-path",
        "scheme-relative",
        "signed-delivery-path",
        "an-address-is-left-alone",
        "a-version-is-left-alone",
    ],
)
def test_scrub_text_says_a_link_without_its_scheme_as_its_host(text, scrubbed):
    assert refusal_evidence.scrub_text(text) == scrubbed


#: A signed link, its signature placed first, in the middle or last.
GLUED_LINKS = [
    "https://scontent-test.cdninstagram.com/v/x.jpg?oh=00_signature-value&oe=6A1B",
    "https://scontent-test.cdninstagram.com/v/x.jpg?stp=a&oh=00_signature-value&oe=6A",
    "https://scontent-test.cdninstagram.com/v/x.jpg?stp=a&oe=6A&oh=00_signature-value",
    "scontent-test.cdninstagram.com/v/x.jpg?stp=a&oh=00_signature-value&oe=6A1B",
]


@pytest.mark.unit
@pytest.mark.parametrize("link", GLUED_LINKS)
@pytest.mark.parametrize(
    "parameter",
    ["access_token=FAKE-TOKEN-1", "fields=id", "x=1"],
    ids=["token", "fields", "x"],
)
def test_scrub_text_leaves_nothing_of_a_link_written_up_against_a_parameter(
    parameter, link
):
    """A parameter's value with a signed link glued to it, no space between:
    neither the token nor any part of the link's signature survives."""
    scrubbed = refusal_evidence.scrub_text(f"bad request {parameter}{link} end")
    # Lower-cased: a link's host pass that ran first would keep the token as
    # part of the host it names, in lower case.
    assert "signature-value" not in scrubbed.lower()
    assert "fake-token-1" not in scrubbed.lower()
    assert scrubbed.startswith("bad request ") and scrubbed.endswith(" end")


@pytest.mark.unit
def test_scrub_text_leaves_plain_text_alone():
    """Control for the cases above: text with nothing to scrub is returned as is."""
    text = "Unsupported get request. The media does not exist."
    assert refusal_evidence.scrub_text(text, secrets=(SECRET,)) == text
    assert refusal_evidence.scrub_text("") == ""


@pytest.mark.unit
def test_scrub_text_drops_every_control_character():
    """NUL is dropped (jsonb refuses it), and so is every other control
    character, so provider text cannot carry a log record across lines."""
    assert refusal_evidence.scrub_text("a\x00b\x00") == "ab"
    text = "a\nb\r\nc\td\x1b[31me\x7ff\x85g\x9fh\x01i"
    assert refusal_evidence.scrub_text(text) == "abcd[31mefghi"


@pytest.mark.unit
def test_scrub_text_is_bounded_at_the_text_limit():
    """Text at the limit is whole; anything longer is cut to the limit."""
    limit = refusal_evidence.TEXT_LIMIT
    exact = "x" * limit
    assert refusal_evidence.scrub_text(exact) == exact
    assert refusal_evidence.scrub_text(exact + "y") == exact
    assert refusal_evidence.scrub_text("x" * (limit * 3)) == exact


@pytest.mark.unit
def test_scrub_text_removes_a_secret_before_it_cuts_so_no_prefix_survives():
    """A secret that straddles the limit is replaced whole, then the text is
    cut: cutting first would leave the secret's first characters in the record."""
    limit = refusal_evidence.TEXT_LIMIT
    text = "x" * (limit - 4) + SECRET + " trailing"
    scrubbed = refusal_evidence.scrub_text(text, secrets=(SECRET,))
    assert len(scrubbed) == limit
    assert SECRET[:4] not in scrubbed


@pytest.mark.unit
@pytest.mark.parametrize(
    "text,scrubbed",
    [
        (
            "/image/authenticated/s--AbC12_-x--/v1/f.jpg",
            "/image/authenticated/s--<SIG>--/v1/f.jpg",
        ),
        ("sig s--AbC12_-x-- and s--DeF34--", "sig s--<SIG>-- and s--<SIG>--"),
    ],
    ids=["in-a-path-without-its-host", "several"],
)
def test_scrub_text_masks_a_delivery_signature_outside_a_link(text, scrubbed):
    """A delivery signature standing outside a link is masked: the signed url
    it comes from does not expire."""
    assert refusal_evidence.scrub_text(text) == scrubbed


@pytest.mark.unit
def test_scrub_text_masks_a_signature_before_it_cuts_so_no_part_survives():
    """A signature that straddles the limit is masked whole, then the text is
    cut: cutting first would leave a signature too short to match."""
    limit = refusal_evidence.TEXT_LIMIT
    scrubbed = refusal_evidence.scrub_text("x" * (limit - 6) + "s--AbC12_-x--")
    assert len(scrubbed) == limit
    assert "AbC" not in scrubbed


@pytest.mark.unit
def test_scrub_text_drops_nul_before_it_matches_so_none_can_split_a_secret():
    """A NUL inside the token or a signature would split it past every match,
    and dropping NUL afterwards would join it again."""
    split = SECRET[:4] + "\x00" + SECRET[4:]
    assert refusal_evidence.scrub_text(split, secrets=(SECRET,)) == "<token>"
    assert refusal_evidence.scrub_text("s--AbC\x0012--") == "s--<SIG>--"


@pytest.mark.unit
@pytest.mark.parametrize(
    "value",
    [None, 190, 1.5, True, b"bytes", ["text"], {"message": "text"}],
    ids=["none", "int", "float", "bool", "bytes", "list", "dict"],
)
def test_scrub_text_of_a_non_string_is_none(value):
    """Only text is provider text: anything else is no message."""
    assert refusal_evidence.scrub_text(value) is None


# --- short and whole -----------------------------------------------------------


@pytest.mark.unit
def test_short_keeps_a_provider_field_as_bounded_text():
    """A short field is text without NUL, cut to the field limit, whatever type
    the provider sent."""
    limit = refusal_evidence.FIELD_LIMIT
    exact = "x" * limit
    assert refusal_evidence.short("OAuthException") == "OAuthException"
    assert refusal_evidence.short(190) == "190"
    assert refusal_evidence.short("") == ""
    assert refusal_evidence.short("a\x00b") == "ab"
    assert refusal_evidence.short(exact) == exact
    assert refusal_evidence.short(exact + "y") == exact


@pytest.mark.unit
def test_short_of_none_is_none():
    """An absent field stays absent; it does not become the text 'None'."""
    assert refusal_evidence.short(None) is None


@pytest.mark.unit
@pytest.mark.parametrize("value", [0, 1, 190, -1, 10**12])
def test_whole_keeps_a_whole_number(value):
    """A provider number that is an int is kept as it is, zero and negatives too."""
    assert refusal_evidence.whole(value) == value


@pytest.mark.unit
@pytest.mark.parametrize(
    "value",
    [True, False, "190", 190.0, 1.5, None, [], {}, b"1"],
    ids=[
        "true",
        "false",
        "text",
        "whole-float",
        "float",
        "none",
        "list",
        "dict",
        "bytes",
    ],
)
def test_whole_drops_anything_that_is_not_a_whole_number(value):
    """Text, floats and bools (an int subclass) are not whole numbers."""
    assert refusal_evidence.whole(value) is None


# --- plain ---------------------------------------------------------------------

#: What the turn records beside every refusal's own facts. `plain` never reads it.
COUNTERS = {
    "graph_attempts": 2,
    "observed_parents": 1,
    "source_fence_drop": 0,
    "listed_parents": 0,
    "cdn_attempts": 1,
}
#: What a container check measures: the boxes read and the sample codecs found.
CONTAINER = {
    "boxes": ["ftyp", "moov", "mdat"],
    "box_count": 3,
    "sample_codecs": ["avc1", "mp4a"],
}
ASKED = "17890000000000003"
HOST = "scontent-test.fbcdn.net"
EXPIRY = "6A1B2C3D"


def fetch_refusal(kind, **facts):
    """A refused fetch's evidence as the adapter and the preparation record it:
    the kind, its facts, and the turn's counters."""
    return refusal_evidence.evidence(kind, counters=dict(COUNTERS), **facts)


def validation_refusal(check, **measured):
    """A failed local check's evidence as the preparation records it: the check,
    what it measured, the bytes judged, the matrix and the turn's counters."""
    return refusal_evidence.evidence(
        "local_validation",
        state="unsupported",
        check=check,
        measured=measured,
        bytes=1_048_576,
        matrix_version="matrix-test",
        counters=dict(COUNTERS),
    )


#: One refusal of each kind of fetch, and the sentence it reads as. The record's
#: other fields (host, expiry, path, trace id, counters) sit beside the facts and
#: are not said.
FETCH_SENTENCES = [
    pytest.param(
        fetch_refusal(
            "graph_error",
            http_status=400,
            code=100,
            error_subcode=33,
            type="GraphMethodException",
            message="Unsupported get request.",
            fbtrace_id="AbC123fakeTrace",
            path=f"/v26.0/{ASKED}",
        ),
        (
            "Instagram refused the read (HTTP 400, code 100/33,"
            " GraphMethodException): Unsupported get request"
        ),
        id="graph-error",
    ),
    pytest.param(
        fetch_refusal(
            "graph_error",
            http_status=403,
            code=24,
            error_subcode=None,
            type="OAuthException",
            message="Media not found",
            fbtrace_id=None,
            path=f"/v26.0/{ASKED}/children",
        ),
        (
            "Instagram refused the read (HTTP 403, code 24, OAuthException):"
            " Media not found"
        ),
        id="graph-error-without-a-subcode",
    ),
    pytest.param(
        fetch_refusal(
            "graph_error",
            http_status=404,
            code=None,
            error_subcode=None,
            type=None,
            message=None,
            fbtrace_id=None,
            path=f"/v26.0/{ASKED}",
        ),
        "Instagram refused the read (HTTP 404)",
        id="graph-error-status-only",
    ),
    pytest.param(
        fetch_refusal(
            "ownership_unproven",
            test="app_scoped_id",
            match={"account_matches": False, "app_scoped_id_matches": False},
        ),
        "Instagram did not show this post as the connected account's",
        id="ownership-unproven",
    ),
    pytest.param(
        fetch_refusal("identity_mismatch", id_matches=False),
        "Instagram returned a different post than the one indexed",
        id="identity-mismatch",
    ),
    pytest.param(
        fetch_refusal("slide_gone", children=2, complete=True, slide_count=4),
        (
            "the chosen slide is no longer in the post: Instagram listed 2 slide(s)"
            " of the 4 indexed"
        ),
        id="slide-gone",
    ),
    pytest.param(
        fetch_refusal("slide_gone", children=0, complete=True, slide_count=3),
        (
            "the chosen slide is no longer in the post: Instagram listed 0 slide(s)"
            " of the 3 indexed"
        ),
        id="slide-gone-none-left",
    ),
    pytest.param(
        fetch_refusal("slide_gone", children=1, complete=True, slide_count=None),
        "the chosen slide is no longer in the post: Instagram listed 1 slide(s)",
        id="slide-gone-without-an-indexed-count",
    ),
    pytest.param(
        fetch_refusal("no_media_link", media_type="VIDEO", has_link=False),
        "Instagram gave no file link for this video",
        id="no-media-link",
    ),
    pytest.param(
        fetch_refusal("no_media_link", media_type=None, has_link=False),
        "Instagram gave no file link for this media",
        id="no-media-link-without-a-type",
    ),
    pytest.param(
        fetch_refusal("untrusted_host", host="cdn.untrusted.example", expiry=None),
        "Instagram's file link points to an untrusted host (cdn.untrusted.example)",
        id="untrusted-host",
    ),
    pytest.param(
        fetch_refusal("untrusted_host", host=None, expiry=None),
        "Instagram's file link points to an untrusted host (unknown)",
        id="untrusted-host-unparsed",
    ),
    pytest.param(
        fetch_refusal("over_byte_cap", cap=40000000, received=40000003, host=HOST),
        (
            "this file is over the 40,000,000-byte limit"
            " (stopped after 40,000,003 bytes)"
        ),
        id="over-byte-cap",
    ),
    pytest.param(
        fetch_refusal("download_budget_spent", seconds=240.0, host=HOST),
        "Instagram's file did not download within the 240 s limit",
        id="download-budget-spent",
    ),
    pytest.param(
        fetch_refusal("download_budget_spent", seconds=None, host=HOST),
        "Instagram's file did not download within its time limit",
        id="download-budget-spent-without-its-seconds",
    ),
    pytest.param(
        refusal_evidence.evidence(
            "window_closed",
            late_seconds=3600,
            tries=7,
            last_refusal=fetch_refusal(
                "cdn_refused", statuses=[403, 404], host=HOST, expiry=EXPIRY
            ),
        ),
        "its file could not be fetched within 60 minutes of its slot (7 tries);"
        " the last was refused: Instagram's file server refused the link twice"
        " (HTTP 403/404)",
        id="window-closed",
    ),
    pytest.param(
        refusal_evidence.evidence(
            "window_closed", late_seconds=3600, tries=0, last_refusal=None
        ),
        "its file could not be fetched within 60 minutes of its slot (0 tries)",
        id="window-closed-before-a-try",
    ),
    pytest.param(
        refusal_evidence.evidence(
            "window_closed", late_seconds=3600, tries=1, last_refusal=None
        ),
        "its file could not be fetched within 60 minutes of its slot (1 try)",
        id="window-closed-after-one-try",
    ),
    pytest.param(
        refusal_evidence.evidence(
            "window_closed",
            late_seconds=3600,
            tries=0,
            last_refusal=refusal_evidence.evidence(
                "not_admitted", reason="asset_unavailable", item_state="removed"
            ),
        ),
        "its file could not be fetched within 60 minutes of its slot (0 tries);"
        " the chosen slide or post is no longer in the index of your past posts",
        id="window-closed-on-a-retired-slide-before-a-try",
    ),
    pytest.param(
        refusal_evidence.evidence(
            "window_closed",
            late_seconds=3600,
            tries=2,
            last_refusal=refusal_evidence.evidence(
                "not_admitted", reason="asset_unavailable", item_state="removed"
            ),
        ),
        "its file could not be fetched within 60 minutes of its slot (2 tries);"
        " the last was refused: the chosen slide or post is no longer in the"
        " index of your past posts",
        id="window-closed-on-a-retired-slide-after-tries",
    ),
    pytest.param(
        fetch_refusal("cdn_refused", statuses=[403, 404], host=HOST, expiry=EXPIRY),
        "Instagram's file server refused the link twice (HTTP 403/404)",
        id="cdn-refused",
    ),
    pytest.param(
        fetch_refusal("cdn_error", statuses=[403, 502], host=HOST, expiry=EXPIRY),
        "Instagram's file server failed (HTTP 403/502)",
        id="cdn-error-after-a-refusal",
    ),
    pytest.param(
        fetch_refusal("cdn_error", statuses=[500], host=HOST, expiry=None),
        "Instagram's file server failed (HTTP 500)",
        id="cdn-error",
    ),
    pytest.param(
        fetch_refusal("cdn_error", statuses=[], host=HOST, expiry=None),
        "Instagram's file server failed (HTTP ?)",
        id="cdn-error-with-no-status-recorded",
    ),
    pytest.param(
        fetch_refusal(
            "wrong_bytes",
            content_type="text/html",
            length=1532,
            http_status=200,
            host=HOST,
        ),
        (
            "Instagram served text/html (1,532 bytes)"
            " instead of a story's image or video"
        ),
        id="wrong-bytes",
    ),
    pytest.param(
        fetch_refusal(
            "wrong_bytes", content_type="", length=0, http_status=200, host=HOST
        ),
        (
            "Instagram served no content type (0 bytes)"
            " instead of a story's image or video"
        ),
        id="wrong-bytes-empty",
    ),
]

#: The bounds a timing check records beside its value (`media_validation._bounds`).
DURATION_BOUNDS = {"min_seconds": 3, "max_seconds": 60}
FPS_BOUNDS = {"min_fps": 23, "max_fps": 60}

#: One local-validation refusal per `_CHECKS` entry, and a second where an entry
#: reads its measurements differently: (check, what it measured, the sentence).
CHECK_CASES = [
    pytest.param(
        "stream_topology",
        {"streams": 1, "video_streams": 0},
        "this file holds no video stream",
        id="stream_topology",
    ),
    pytest.param(
        "duration",
        {"duration_seconds": "145/2", "fps": "30/1", **DURATION_BOUNDS},
        "this video is 72.5 s long; stories take 3 to 60 s",
        id="duration",
    ),
    pytest.param(
        "duration",
        {"duration_seconds": "2", "fps": "30/1", **DURATION_BOUNDS},
        "this video is 2 s long; stories take 3 to 60 s",
        id="duration-whole-seconds",
    ),
    pytest.param(
        "duration",
        {"duration_seconds": "7/3", "fps": "30/1", "video_frames": 70},
        "this video is 2.33 s long",
        id="duration-recorded-without-its-bounds",
    ),
    pytest.param(
        "fps",
        {"duration_seconds": "10", "fps": "20/1", **FPS_BOUNDS},
        "this video runs at 20 fps; stories take 23 to 60",
        id="fps",
    ),
    pytest.param(
        "fps",
        {"duration_seconds": "10", "fps": "121/2", **FPS_BOUNDS},
        "this video runs at 60.5 fps; stories take 23 to 60",
        id="fps-fractional",
    ),
    pytest.param(
        "fps",
        {"duration_seconds": "10", "fps": "15000/1001", "video_frames": 150},
        "this video runs at 14.99 fps",
        id="fps-recorded-without-its-bounds",
    ),
    pytest.param(
        "video_codec",
        {
            **CONTAINER,
            "sample_codecs": ["avc1", "vp09", "Opus"],
            "refused_codecs": ["vp09", "Opus"],
        },
        (
            "this video carries vp09, Opus, which stories do not take: they take"
            " H.264 or HEVC video and AAC audio"
        ),
        id="video_codec",
    ),
    pytest.param(
        "video_codec",
        {},
        (
            "this video carries a stream, which stories do not take: they take H.264"
            " or HEVC video and AAC audio"
        ),
        id="video_codec-unnamed",
    ),
    pytest.param(
        "image_format",
        {"format": "PNG"},
        "this image is PNG, not a JPEG",
        id="image_format",
    ),
    pytest.param(
        "image_format",
        {"format": None},
        "this image is another format, not a JPEG",
        id="image_format-unnamed",
    ),
    pytest.param(
        "malformed_image",
        {},
        "this image is damaged or not an image",
        id="malformed_image",
    ),
    pytest.param(
        "malformed_container",
        CONTAINER,
        "this video file is damaged",
        id="malformed_container",
    ),
    pytest.param(
        "byte_limit",
        {"bytes": 52428801, "cap": 52428800},
        "this file is 52,428,801 bytes; the limit is 52,428,800",
        id="byte_limit",
    ),
    pytest.param(
        "malformed_video",
        {},
        "this video's stream is damaged",
        id="malformed_video",
    ),
    pytest.param(
        "external_reference",
        CONTAINER,
        "this video refers to media outside its own file",
        id="external_reference",
    ),
    pytest.param(
        "derivation_bytes",
        {"bytes": 104_857_601, "limit": 100_000_000},
        "the file Instagram fetches is 104,857,601 bytes; stories take up to"
        " 100,000,000",
        id="derivation_bytes",
    ),
    pytest.param(
        "derivation_moov_position",
        {"boxes": ["ftyp", "mdat"]},
        "the video Instagram fetches has its index after its media; stories need"
        " it at the front",
        id="derivation_moov_position",
    ),
    pytest.param(
        "derivation_edit_list",
        {"edit_lists": 2},
        "the video Instagram fetches has an edit list; stories take none",
        id="derivation_edit_list",
    ),
    pytest.param(
        "derivation_audio_codec",
        {"codec": "ac-3"},
        "the video Instagram fetches carries ac-3 audio; stories take AAC",
        id="derivation_audio_codec",
    ),
    pytest.param(
        "derivation_audio_codec",
        {},
        "the video Instagram fetches carries unnamed audio; stories take AAC",
        id="derivation_audio_codec-unnamed",
    ),
    pytest.param(
        "derivation_audio_channels",
        {"channels": 6, "limit": 2},
        "the video Instagram fetches has 6 audio channels; stories take up to 2",
        id="derivation_audio_channels",
    ),
    pytest.param(
        "derivation_audio_rate",
        {"hz": 96_000, "limit": 48_000},
        "the video Instagram fetches has audio at 96,000 Hz; stories take up to 48,000",
        id="derivation_audio_rate",
    ),
]

DEAD_STATUS = "Error: Media upload has failed with error code 2207026"

#: A container Instagram would not process, as the publish pipeline records it,
#: and the sentence it reads as.
PUBLISH_SENTENCES = [
    pytest.param(
        refusal_evidence.evidence(
            "container_dead", status_code="ERROR", status=DEAD_STATUS
        ),
        f"Instagram could not process this story's media (ERROR): {DEAD_STATUS}",
        id="container-dead",
    ),
    pytest.param(
        refusal_evidence.evidence("container_dead", status_code="ERROR", status=None),
        "Instagram could not process this story's media (ERROR)",
        id="container-dead-without-a-status",
    ),
    pytest.param(
        refusal_evidence.evidence("container_dead", status_code="EXPIRED", status=None),
        "Instagram let this story's media expire before it was posted (EXPIRED)",
        id="container-expired",
    ),
    pytest.param(
        refusal_evidence.evidence(
            "container_dead",
            status_code="ERROR",
            status=f"Error: media {ASKED} could not be fetched.",
        ),
        (
            "Instagram could not process this story's media (ERROR):"
            " Error: media <id> could not be fetched"
        ),
        id="container-dead-naming-an-object",
    ),
]

#: What carries no sentence: no record, and a value that is not a record.
NO_SENTENCE = [
    pytest.param(None, id="none"),
    pytest.param("local_validation", id="text"),
    pytest.param(["kind", "local_validation"], id="list"),
    pytest.param(7, id="number"),
]

#: A record with nothing specific still says what it holds.
HELD_SENTENCES = [
    pytest.param(
        {}, "the fetch was refused (unknown) and no detail was recorded", id="no-kind"
    ),
    pytest.param(
        {"v": 1, "kind": None},
        "the fetch was refused (unknown) and no detail was recorded",
        id="null-kind",
    ),
    pytest.param(
        fetch_refusal("unrecorded", error="MediaTerminalError"),
        "the fetch was refused (MediaTerminalError) and no detail was recorded",
        id="unrecorded",
    ),
    pytest.param(
        fetch_refusal("no_such_kind", reason="unmapped"),
        "the fetch was refused (no_such_kind) and no detail was recorded",
        id="unknown-kind",
    ),
    pytest.param(
        fetch_refusal("slide_changed", children=2, complete=False),
        "Instagram's slide list was incomplete (2 listed), so the chosen slide"
        " could not be confirmed",
        id="slide-changed-incomplete",
    ),
    pytest.param(
        fetch_refusal("slide_changed", children=3, complete=True),
        "Instagram's slide list was complete (3 listed) but did not include the"
        " chosen slide",
        id="slide-changed-complete",
    ),
    pytest.param(
        {"v": 1, "kind": "local_validation", "state": "unsupported"},
        "this file failed a check that was not named",
        id="no-check",
    ),
    pytest.param(
        {
            "v": 1,
            "kind": "local_validation",
            "state": "validation_pending",
            "check": "deadline",
            "measured": {},
        },
        "this file could not be fully checked (deadline)",
        id="pending",
    ),
]

#: Why a preparation was not admitted, for a park no refusal backs: only what
#: the reason and the item's state support, so a retired item never reads as a
#: post gone from Instagram.
NOT_ADMITTED_SENTENCES = [
    pytest.param(
        refusal_evidence.evidence(
            "not_admitted", reason="asset_unavailable", item_state="removed"
        ),
        "the chosen slide or post is no longer in the index of your past posts",
        id="not-admitted-retired",
    ),
    pytest.param(
        refusal_evidence.evidence(
            "not_admitted", reason="asset_unavailable", item_state="available"
        ),
        "the chosen post could not be fetched, and no detail was recorded",
        id="not-admitted-unavailable",
    ),
    pytest.param(
        refusal_evidence.evidence(
            "not_admitted", reason="unsupported", item_state="available"
        ),
        "this media was judged one stories do not take",
        id="not-admitted-unsupported",
    ),
    pytest.param(
        refusal_evidence.evidence(
            "not_admitted", reason="selected_asset_changed", item_state="available"
        ),
        "the chosen post's content changed",
        id="not-admitted-changed",
    ),
    pytest.param(
        refusal_evidence.evidence(
            "not_admitted", reason="made_up_reason", item_state="available"
        ),
        "the chosen post was not prepared (made_up_reason), and no detail was recorded",
        id="not-admitted-unknown-reason",
    ),
]

#: Why a story went into review by a route that refused nothing.
REVIEW_SENTENCES = [
    pytest.param(
        refusal_evidence.evidence("container_pending", tries=5),
        "Instagram did not report this story's media as ready on the last of 5 tries",
        id="container-pending",
    ),
    pytest.param(
        refusal_evidence.evidence("answer_lost", tries=5),
        "Instagram's answer was lost on the last of 5 tries to prepare this"
        " story's media",
        id="answer-lost",
    ),
    pytest.param(
        refusal_evidence.evidence("budget_spent", tries=5),
        "we hit a fault on our side 5 times trying to post this story",
        id="budget-spent",
    ),
    pytest.param(
        refusal_evidence.evidence(
            "budget_spent", tries=8, trying_to="fetch this story's file from Instagram"
        ),
        "we hit a fault on our side 8 times trying to fetch this story's file"
        " from Instagram",
        id="budget-spent-fetching",
    ),
    pytest.param(
        refusal_evidence.evidence("publish_unconfirmed", checks=12),
        "Instagram's answer to the post was lost, and it could not be confirmed"
        " as posted (12 checks)",
        id="publish-unconfirmed",
    ),
    pytest.param(
        refusal_evidence.evidence("approved_stale", days=3),
        "it was approved more than 3 days ago and has waited since",
        id="approved-stale",
    ),
    pytest.param(
        refusal_evidence.evidence("publishing_disabled"),
        "direct publishing was off when this Story was ready",
        id="publishing-disabled",
    ),
    pytest.param(
        refusal_evidence.evidence("link_to_add"),
        "it had a link to add, and Storydump can't add links",
        id="link-to-add",
    ),
    pytest.param(
        refusal_evidence.evidence("item_removed"),
        "the item was removed from the library",
        id="item-removed",
    ),
    pytest.param(
        refusal_evidence.evidence("publish_unclear"),
        "Instagram's answer did not say whether it posted this story",
        id="publish-unclear",
    ),
]

#: Every kind `plain` speaks of: those with a case above, and local validation.
KINDS = sorted(
    {
        case.values[0]["kind"]
        for case in FETCH_SENTENCES
        + PUBLISH_SENTENCES
        + NOT_ADMITTED_SENTENCES
        + REVIEW_SENTENCES
    }
    | {"local_validation"}
)


@pytest.mark.unit
@pytest.mark.parametrize(
    "refusal,sentence", FETCH_SENTENCES + PUBLISH_SENTENCES + NOT_ADMITTED_SENTENCES
)
def test_plain_says_why_each_kind_was_refused(refusal, sentence):
    """One sentence per refusal, from its facts alone: the record's host, expiry,
    path, trace id and counters are not in it, and a dead container is said by
    its status and Instagram's own words for it."""
    assert refusal_evidence.plain(refusal) == sentence


@pytest.mark.unit
@pytest.mark.parametrize("refusal,sentence", REVIEW_SENTENCES)
def test_plain_says_why_each_route_put_its_story_in_review(refusal, sentence):
    """A route into review that refused nothing says its own reason, with the
    count it kept: the tries spent, the checks made, the days waited."""
    assert refusal_evidence.plain(refusal) == sentence


@pytest.mark.unit
def test_every_review_kind_has_its_sentence_above():
    """A new review kind with no case here could reach a card with words
    nobody has read."""
    assert {case.values[0]["kind"] for case in REVIEW_SENTENCES} == set(
        refusal_evidence.REVIEW_KINDS
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    "refusal,sentence",
    [
        (
            refusal_evidence.evidence("container_pending", tries=1),
            "Instagram did not report this story's media as ready on the last of 1 try",
        ),
        (
            refusal_evidence.evidence("budget_spent", tries=1),
            "we hit a fault on our side 1 time trying to post this story",
        ),
        (
            refusal_evidence.evidence("publish_unconfirmed", checks=1),
            "Instagram's answer to the post was lost, and it could not be"
            " confirmed as posted (1 check)",
        ),
        (
            refusal_evidence.evidence("approved_stale", days=1),
            "it was approved more than 1 day ago and has waited since",
        ),
    ],
)
def test_a_count_of_one_is_said_in_the_singular(refusal, sentence):
    assert refusal_evidence.plain(refusal) == sentence


@pytest.mark.unit
@pytest.mark.parametrize("refusal", [case.values[0] for case in REVIEW_SENTENCES])
def test_a_review_reason_opens_with_why(refusal):
    """Nothing refused a story these routes put in review, so its line says
    why rather than "Refused"."""
    assert refusal_evidence.label(refusal) == "Why"


@pytest.mark.unit
@pytest.mark.parametrize(
    "refusal",
    [case.values[0] for case in FETCH_SENTENCES + PUBLISH_SENTENCES]
    + [
        validation_refusal("duration", duration_seconds="61"),
        {"kind": None},
        {"kind": ["budget_spent"]},
        None,
        "x",
    ],
)
def test_a_refusal_and_anything_else_opens_with_refused(refusal):
    assert refusal_evidence.label(refusal) == "Refused"


NOT_ACCEPTED = "Instagram did not accept it"
NOT_HANDED = "its file could not be handed to Instagram"
NOT_READ = "its file could not be read from Google Drive"


@pytest.mark.unit
@pytest.mark.parametrize(
    "error,why",
    [
        ({"type": "TransitError"}, NOT_HANDED),
        ({"type": "TransitNotReady"}, NOT_HANDED),
        (
            {
                "type": "PastPostsEffectRefused",
                "reason": "past_posts_upload_uncertain",
            },
            NOT_HANDED,
        ),
        ({"type": "MetaTerminalError", "code": 9004}, NOT_HANDED),
        ({"type": "MediaRetryableError"}, NOT_READ),
        ({"type": "MediaLostResponse"}, NOT_READ),
        ({"type": "MediaCredentialDead"}, NOT_READ),
        ({"type": "MediaSourceGone"}, NOT_READ),
        ({"type": "MetaRetryableError", "code": 24}, NOT_ACCEPTED),
        ({"type": "MetaCapDeferral", "code": 9}, NOT_ACCEPTED),
        (
            {"type": "MetaRetryableError", "code": 190},
            "Instagram no longer accepts this account's connection",
        ),
    ],
    ids=[
        "upload-refused",
        "frame-never-served",
        "past-post-upload",
        "instagram-could-not-fetch-it",
        "drive-refused",
        "drive-lost-answer",
        "drive-access-gone",
        "drive-source-gone",
        "instagram-refused",
        "instagram-limit",
        "instagram-connection-dead",
    ],
)
def test_a_story_never_posted_says_what_went_wrong(error, why):
    assert refusal_evidence.not_posted(error) == f"Not posted: {why}."


@pytest.mark.unit
@pytest.mark.parametrize(
    "refusal,sentence", FETCH_SENTENCES + PUBLISH_SENTENCES + REVIEW_SENTENCES
)
def test_a_story_never_posted_says_the_refusal_it_holds_before_its_type(
    refusal, sentence
):
    error = {"type": "MetaRetryableError", "code": 24, "refusal": refusal}
    assert refusal_evidence.not_posted(error) == f"Not posted: {sentence}."


@pytest.mark.unit
@pytest.mark.parametrize(
    "error",
    [
        {},
        None,
        "not a record",
        {"type": "ReadTimeout"},
        {"type": "PastPostsEffectRefused", "reason": "past_posts_operation_unresolved"},
        # No call was made, so nobody refused anything.
        {"type": "MetaRetryableError", "code": 0},
        {"refusal": "not a record"},
    ],
    ids=["empty", "none", "text", "no-words", "our-own", "no-call", "no-record"],
)
def test_a_story_never_posted_claims_no_reason_it_does_not_know(error):
    assert refusal_evidence.not_posted(error) == "Not posted."


@pytest.mark.unit
def test_review_error_holds_the_reason_as_the_refusal_the_card_reads():
    """The operator's type and message beside the reason, under `refusal`,
    where `intent_ledger.settlement` reads it for the card."""
    error = refusal_evidence.review_error(
        "JobBudgetSpent", "the publish job's budget is spent", "budget_spent", tries=5
    )
    assert error == {
        "type": "JobBudgetSpent",
        "code": None,
        "message": "the publish job's budget is spent",
        "refusal": {"v": 1, "kind": "budget_spent", "tries": 5},
    }
    assert json.loads(json.dumps(error)) == error, "stored as jsonb as it is"


@pytest.mark.unit
def test_a_list_is_said_once_per_item_and_says_how_many_more_it_holds():
    """A codec a file carries twice is named once, and a list past the first
    few items says how many more there are."""
    twice = validation_refusal("video_codec", refused_codecs=["mp4v", "mp4v", "ac-3"])
    assert refusal_evidence.plain(twice).startswith(
        "this video carries mp4v, ac-3, which"
    )
    many = validation_refusal(
        "video_codec", refused_codecs=[f"c{i:02}" for i in range(11)]
    )
    assert refusal_evidence.plain(many).startswith(
        "this video carries c00, c01, c02, c03, c04, c05, c06, c07 and 3 more, which"
    )


@pytest.mark.unit
@pytest.mark.parametrize("check,measured,sentence", CHECK_CASES)
def test_plain_says_what_each_local_validation_check_found(check, measured, sentence):
    """The check that failed and the value it measured, in one sentence. The rest
    of what was measured (boxes, dimensions, frame counts) and the record's
    bookkeeping are not in it."""
    assert refusal_evidence.plain(validation_refusal(check, **measured)) == sentence


@pytest.mark.unit
def test_every_check_the_table_has_words_for_has_a_case_above():
    """A check added to `_CHECKS` without a case in `CHECK_CASES` fails here, so
    no entry of the table goes unpinned."""
    assert {case.values[0] for case in CHECK_CASES} == set(refusal_evidence._CHECKS)


@pytest.mark.unit
@pytest.mark.parametrize(
    "value", ["N/A", "0/0"], ids=["not-a-number", "zero-denominator"]
)
def test_plain_keeps_a_timing_it_cannot_read_as_a_number_as_the_text_it_is(value):
    """A duration or a frame rate that is not a fraction (ffprobe's `N/A` and
    `0/0`) is said as it was recorded: not dropped, and not an error."""
    duration = validation_refusal("duration", duration_seconds=value, **DURATION_BOUNDS)
    fps = validation_refusal("fps", fps=value, **FPS_BOUNDS)
    assert refusal_evidence.plain(duration) == (
        f"this video is {value} s long; stories take 3 to 60 s"
    )
    assert refusal_evidence.plain(fps) == (
        f"this video runs at {value} fps; stories take 23 to 60"
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    "value",
    [None, "40000000", 40000000.0, True, [40000000]],
    ids=["none", "text", "float", "bool", "list"],
)
def test_plain_says_a_question_mark_for_a_count_that_is_not_a_whole_number(value):
    """A count held as anything but a whole number reads as ?, so a field that is
    not a number never reaches the sentence as itself."""
    refusal = fetch_refusal("over_byte_cap", cap=value, received=value, host=HOST)
    assert refusal_evidence.plain(refusal) == (
        "this file is over the ?-byte limit (stopped after ? bytes)"
    )


@pytest.mark.unit
@pytest.mark.parametrize("refusal", NO_SENTENCE)
def test_plain_is_none_only_for_what_is_not_a_record(refusal):
    """No record, and a value that is not one, have nothing to say."""
    assert refusal_evidence.plain(refusal) is None


@pytest.mark.unit
@pytest.mark.parametrize("refusal,sentence", HELD_SENTENCES)
def test_plain_says_what_a_record_with_nothing_specific_holds(refusal, sentence):
    """A refusal recorded without evidence names its error's class, an unknown
    kind names itself, a changed slide its count, a validation with no check
    says so, and a pending result is not called a failure."""
    assert refusal_evidence.plain(refusal) == sentence


@pytest.mark.unit
def test_the_table_has_words_for_every_check_the_validator_refuses_by():
    """Each check a file can be refused by (`media_validation.UNSUPPORTED_CHECKS`,
    the closed set `UnsupportedMedia` carries) has its sentence, and so does
    each check it no longer makes (`LEGACY_CHECKS`), for the refusals stored
    under one; the table holds no other."""
    assert set(refusal_evidence._CHECKS) == (
        media_validation.UNSUPPORTED_CHECKS | refusal_evidence.LEGACY_CHECKS
    )
    assert not media_validation.UNSUPPORTED_CHECKS & refusal_evidence.LEGACY_CHECKS


@pytest.mark.unit
@pytest.mark.parametrize(
    "object_id", [ASKED, "178900000000001"], ids=["a-media-id", "fifteen-digits"]
)
def test_a_long_object_id_in_a_provider_message_is_masked(object_id):
    """Instagram echoes the object it refused; a run of 15 or more digits is
    said as <id>, and a shorter number is kept."""
    sentence = refusal_evidence.plain(
        fetch_refusal(
            "graph_error",
            http_status=400,
            code=100,
            error_subcode=33,
            message=f"Object with ID '{object_id}' does not exist (#12345678901234)",
        )
    )
    assert object_id not in sentence
    assert "'<id>'" in sentence and "12345678901234" in sentence


@pytest.mark.unit
@pytest.mark.parametrize(
    "refusal",
    [
        pytest.param(
            validation_refusal("duration", duration_seconds="1e400"), id="huge-timing"
        ),
        pytest.param(fetch_refusal("cdn_refused", statuses=5), id="statuses-int"),
        pytest.param(
            {"v": 1, "kind": "local_validation", "check": "duration", "measured": [1]},
            id="measured-list",
        ),
        pytest.param(
            validation_refusal("video_codec", refused_codecs=[1, 2]), id="codecs-ints"
        ),
    ],
)
def test_plain_never_raises_on_a_field_of_the_wrong_type(refusal):
    """The park's transaction and the settled-card sweep call `plain`: a
    malformed record gives a sentence or None, never an exception."""
    sentence = refusal_evidence.plain(refusal)
    assert sentence is None or isinstance(sentence, str)


@pytest.mark.unit
@pytest.mark.parametrize(
    "refusal,sentence",
    [
        pytest.param(
            validation_refusal(
                "made_up_check", boxes=["ftyp", "moov"], box_count=3, packet_pos=12
            ),
            "this file failed the made_up_check check (boxes ftyp, moov; box_count 3;"
            " packet_pos 12)",
            id="with-measurements",
        ),
        pytest.param(
            validation_refusal("made_up_check"),
            "this file failed the made_up_check check",
            id="nothing-measured",
        ),
        pytest.param(
            {"v": 1, "kind": "local_validation", "check": "made_up_check"},
            "this file failed the made_up_check check",
            id="no-measured-field",
        ),
    ],
)
def test_plain_names_a_check_it_has_no_words_for_and_what_it_measured(
    refusal, sentence
):
    """A check outside the table is named with what it measured, as plain text,
    so a new check's refusal is still said before anyone writes its sentence."""
    assert "made_up_check" not in refusal_evidence._CHECKS
    assert refusal_evidence.plain(refusal) == sentence


@pytest.mark.unit
def test_the_generic_check_sentence_is_bounded_and_holds_no_repr():
    """At the validator's maxima (32 items of 64 characters per list) the line
    stays within the text limit, and lists read as plain text."""
    measured = {f"key_{i}": ["x" * 64] * 32 for i in range(12)}
    sentence = refusal_evidence.plain(validation_refusal("made_up_check", **measured))
    assert len(sentence) <= refusal_evidence.TEXT_LIMIT
    assert "[" not in sentence and "'" not in sentence


@pytest.mark.unit
@pytest.mark.parametrize("kind", KINDS)
def test_plain_does_not_raise_on_a_refusal_missing_its_fields(kind):
    """A record holding only its kind still answers, with a sentence or None and
    never an error: the card and the notice are built on the answer."""
    sentence = refusal_evidence.plain({"kind": kind})
    assert sentence is None or isinstance(sentence, str)


@pytest.mark.unit
@pytest.mark.parametrize("check", sorted(refusal_evidence._CHECKS))
def test_plain_does_not_raise_on_a_check_that_measured_nothing(check):
    """Each entry of the table copes with a measurement that is absent, null or
    empty."""
    for record in ({}, {"measured": None}, {"measured": {}}):
        refusal = {"v": 1, "kind": "local_validation", "check": check, **record}
        sentence = refusal_evidence.plain(refusal)
        assert sentence is None or isinstance(sentence, str), record


# --- the park notice -----------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "evidence,notice",
    [
        pytest.param(
            validation_refusal("malformed_container", **CONTAINER),
            (
                "This story from your Instagram past posts could not be prepared."
                " Refused: this video file is damaged. Open the Queue to review it."
            ),
            id="local-validation",
        ),
        pytest.param(
            fetch_refusal("over_byte_cap", cap=40000000, received=40000003, host=HOST),
            (
                "This story from your Instagram past posts could not be prepared."
                " Refused: this file is over the 40,000,000-byte limit"
                " (stopped after 40,000,003 bytes). Open the Queue to review it."
            ),
            id="over-byte-cap",
        ),
        pytest.param(
            fetch_refusal(
                "ownership_unproven",
                test="app_scoped_id",
                match={"account_matches": False, "app_scoped_id_matches": False},
            ),
            (
                "This story from your Instagram past posts could not be prepared."
                " Refused: Instagram did not show this post as the connected"
                " account's. Open the Queue to review it."
            ),
            id="ownership-unproven",
        ),
    ],
)
def test_the_park_notice_says_why_when_the_refusal_does(evidence, notice):
    """A story parked for a refused fetch is told why, in the refusal's own
    sentence, between what happened and where to review it."""
    assert instagram_publish._park_notice(evidence) == notice


@pytest.mark.unit
@pytest.mark.parametrize("evidence", NO_SENTENCE)
def test_the_park_notice_says_no_reason_was_recorded_when_there_is_no_record(
    evidence,
):
    """No evidence, or evidence that is not a record: the notice says no reason
    was recorded, and names no cause the record cannot support."""
    assert instagram_publish._park_notice(evidence) == (
        "This story from your Instagram past posts could not be prepared."
        " Refused: no reason was recorded. Open the Queue to review it."
    )


@pytest.mark.unit
@pytest.mark.parametrize("evidence,sentence", HELD_SENTENCES)
def test_the_park_notice_says_what_a_record_holds(evidence, sentence):
    """A record with nothing specific is still said, never the generic line."""
    notice = instagram_publish._park_notice(evidence)
    assert f"Refused: {sentence}." in notice
    assert "unavailable or changed" not in notice


@pytest.mark.unit
@pytest.mark.parametrize("evidence,sentence", NOT_ADMITTED_SENTENCES)
def test_the_park_notice_says_why_a_preparation_was_not_admitted(evidence, sentence):
    """A park no refusal backs records why its preparation was not admitted,
    and its notice says that record's sentence, the one its card says, and
    never that the post is no longer available."""
    notice = instagram_publish._park_notice(evidence)
    assert notice == (
        "This story from your Instagram past posts could not be prepared."
        f" Refused: {sentence}. Open the Queue to review it."
    )
    assert "no longer available" not in notice


@pytest.mark.unit
def test_the_not_admitted_record_holds_the_reason_and_the_items_state():
    """The record a park no refusal backs keeps the admission reason and the
    item's state the park read under the story's lock, and nothing else."""
    assert instagram_publish._not_admitted(
        "asset_unavailable", {"media_item_state": "removed"}
    ) == {
        "v": refusal_evidence.VERSION,
        "kind": "not_admitted",
        "reason": "asset_unavailable",
        "item_state": "removed",
    }
