"""The real Meta adapter (#1220): what it sends, how it maps answers
to the typed taxonomy the pipeline routes on, that an effect is attempted
ONCE, and that the token never leaks."""

from __future__ import annotations

import logging
from urllib.parse import parse_qs

import httpx
import pytest

from src.services.target import egress
from src.services.target.egress import EgressRefused
from src.services.target.ig_credentials import IgCredentialDead
from src.services.target.instagram_graph import (
    DEFAULT_GRAPH_VERSION,
    OAUTH_ERROR_CODE,
    InstagramGraphAdapter,
    version_line,
)
from src.services.target.meta_adapter import (
    MetaCapDeferral,
    MetaLostResponse,
    MetaRetryableError,
    MetaTerminalError,
    says_no,
)
from tests.src.services.target.conftest import SIGNED, SIGNED_PARTS

TOKEN = "IGQVJsecretTOKENvalue"
REF = "17841400000000001"
WS = "ws-1"


def _adapter(handler, *, token=TOKEN, resolver=None, seen_reads=None):
    async def token_for_account(ref, *, workspace_id=None):
        if seen_reads is not None:
            seen_reads.append((ref, workspace_id))
        if token is None:
            raise IgCredentialDead(
                f"no ig_login credential for Instagram account {ref}"
                " — connect Instagram for this destination"
            )
        return token

    return InstagramGraphAdapter(
        token_for_account=token_for_account,
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        # The floor pins the host to a resolved address; a static answer keeps
        # DNS out of the test and the request's Host header names the host.
        resolver=resolver or (lambda host: ["93.184.216.34"]),
    )


def _form(request) -> dict:
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


@pytest.mark.parametrize(
    "env,said",
    [
        ({}, f"{DEFAULT_GRAPH_VERSION} (the default)"),
        ({"META_GRAPH_VERSION": ""}, f"{DEFAULT_GRAPH_VERSION} (the default)"),
        ({"META_GRAPH_VERSION": "v23.0"}, "v23.0 (META_GRAPH_VERSION)"),
    ],
)
def test_the_start_line_names_the_version_and_what_set_it(env, said):
    assert version_line(env) == f"Instagram Graph API version {said}"


class TestWhatItSends:
    async def test_an_image_story_container_pulls_the_image_url_with_a_bearer_token(
        self,
    ):
        seen = {}

        def handler(request):
            seen["url"] = str(request.url)
            seen["host"] = request.headers["host"]
            seen["path"] = request.url.path
            seen["auth"] = request.headers.get("authorization")
            seen["form"] = _form(request)
            return httpx.Response(200, json={"id": "ctr-1"})

        a = _adapter(handler)
        assert (
            await a.create_container(
                REF, media_url="https://cdn/x.jpg", media_kind="image"
            )
            == "ctr-1"
        )
        assert seen["host"] == "graph.instagram.com"
        assert seen["path"] == f"/v25.0/{REF}/media"
        assert seen["auth"] == f"Bearer {TOKEN}"
        assert seen["form"] == {
            "media_type": "STORIES",
            "image_url": "https://cdn/x.jpg",
        }
        assert TOKEN not in seen["url"]

    async def test_a_video_story_container_uses_video_url(self):
        seen = {}

        def handler(request):
            seen["form"] = _form(request)
            return httpx.Response(200, json={"id": "ctr-2"})

        await _adapter(handler).create_container(
            REF, media_url="https://cdn/x.mp4", media_kind="video", caption="ignored"
        )
        assert (
            seen["form"]["video_url"] == "https://cdn/x.mp4"
            and "caption" not in seen["form"]
        )

    async def test_status_publish_and_usage_name_their_endpoints(self):
        calls = []

        def handler(request):
            path = request.url.path
            calls.append((request.method, path))
            assert request.headers["authorization"] == f"Bearer {TOKEN}"
            assert "access_token" not in str(request.url)
            if path.endswith("/media_publish"):
                assert _form(request) == {"creation_id": "ctr-1"}
                return httpx.Response(200, json={"id": "media-9"})
            if path.endswith("/content_publishing_limit"):
                return httpx.Response(
                    200,
                    json={"data": [{"quota_usage": 3, "config": {"quota_total": 100}}]},
                )
            assert request.url.params["fields"] == "status_code,status"
            return httpx.Response(200, json={"id": "ctr-1", "status_code": "FINISHED"})

        a = _adapter(handler)
        assert await a.container_status("ctr-1", provider_account_ref=REF) == "FINISHED"
        assert await a.publish(REF, "ctr-1") == "media-9"
        assert await a.usage(REF) == {"quota_usage": 3, "quota_total": 100}
        assert calls == [
            ("GET", "/v25.0/ctr-1"),
            ("POST", f"/v25.0/{REF}/media_publish"),
            ("GET", f"/v25.0/{REF}/content_publishing_limit"),
        ]

    async def test_a_dead_container_carries_metas_own_reason(self):
        """Meta's `status` text is its only answer for a container it would
        not process: it rides on the status, scrubbed for the ledger."""

        def handler(request):
            code = request.url.path.rsplit("/", 1)[-1]
            if code == "live":
                return httpx.Response(200, json={"status_code": "IN_PROGRESS"})
            return httpx.Response(
                200,
                json={
                    "status_code": "ERROR",
                    "status": f"Error: upload failed with error code 2207026 {TOKEN}",
                },
            )

        a = _adapter(handler)
        dead = await a.container_status("dead", provider_account_ref=REF)
        assert dead == "ERROR"
        assert dead.reason == "Error: upload failed with error code 2207026 <token>"
        live = await a.container_status("live", provider_account_ref=REF)
        assert live == "IN_PROGRESS" and live.reason is None

    async def test_the_workspace_reaches_the_token_reader(self):
        reads = []

        def handler(request):
            return httpx.Response(200, json={"id": "x", "status_code": "FINISHED"})

        a = _adapter(handler, seen_reads=reads)
        await a.create_container(
            REF, media_url="u", media_kind="image", workspace_id=WS
        )
        await a.container_status("ctr-1", provider_account_ref=REF, workspace_id=WS)
        await a.publish(REF, "ctr-1", workspace_id=WS)
        assert reads == [(REF, WS)] * 3


class TestOneAttemptPerEffect:
    """The floor's default retries a transport fault; an effect must not be
    POSTed twice (#1276: a ReadTimeout after Meta accepts the publish must
    not re-send the same creation_id)."""

    async def test_a_transport_fault_on_publish_is_lost_after_exactly_one_request(self):
        requests = []

        def handler(request):
            requests.append(request.method)
            raise httpx.ReadTimeout("slow")

        with pytest.raises(MetaLostResponse):
            await _adapter(handler).publish(REF, "ctr-1")
        assert requests == ["POST"]

    async def test_a_transport_fault_on_create_is_lost_after_exactly_one_request(self):
        requests = []

        def handler(request):
            requests.append(request.method)
            raise httpx.ConnectError("boom")

        with pytest.raises(MetaLostResponse):
            await _adapter(handler).create_container(
                REF, media_url="u", media_kind="image"
            )
        assert requests == ["POST"]

    async def test_a_read_may_retry_once(self):
        requests = []

        def handler(request):
            requests.append(request.method)
            if len(requests) == 1:
                raise httpx.ReadTimeout("slow")
            return httpx.Response(200, json={"status_code": "IN_PROGRESS"})

        assert (
            await _adapter(handler).container_status("ctr-1", provider_account_ref=REF)
            == "IN_PROGRESS"
        )
        assert requests == ["GET", "GET"]


class TestTheTaxonomy:
    @pytest.mark.parametrize(
        "code, expected",
        [
            (9, MetaCapDeferral),
            (9004, MetaTerminalError),
            (4, MetaRetryableError),
            (190, MetaRetryableError),
        ],
    )
    async def test_an_error_body_is_routed_by_code(self, code, expected):
        def handler(request):
            return httpx.Response(
                400,
                json={
                    "error": {
                        "message": f"nope {TOKEN}",
                        "code": code,
                        "error_subcode": 2207001,
                    }
                },
            )

        with pytest.raises(expected) as info:
            await _adapter(handler).create_container(
                REF, media_url="u", media_kind="image"
            )
        assert info.value.code == code and TOKEN not in str(info.value)

    async def test_a_transport_failure_is_a_lost_response_without_the_token(self):
        def handler(request):
            raise httpx.ConnectError(f"boom {TOKEN}")

        with pytest.raises(MetaLostResponse) as info:
            await _adapter(handler).publish(REF, "ctr-1")
        assert TOKEN not in str(info.value)

    async def test_a_refused_egress_is_retryable_not_lost(self):
        """The floor refusing to call (a private address here) means nothing
        left the process: the effect did not happen, so the ladder may retry.
        A park would hand a DNS blip to a human a day later."""

        def handler(request):  # pragma: no cover — the floor never calls it
            raise AssertionError("refused calls do not reach the transport")

        a = _adapter(handler, resolver=lambda host: ["10.0.0.7"])
        with pytest.raises(MetaRetryableError) as info:
            await a.publish(REF, "ctr-1")
        assert info.value.code == 0 and "refused" in str(info.value)
        assert says_no(info.value)

    async def test_a_publish_answered_by_a_refused_redirect_is_lost(self):
        """The other side of the refusal above: this call was made, and the
        floor refused to follow its answer. The publish may have landed."""

        def handler(request):
            return httpx.Response(
                302, headers={"location": "https://www.instagram.com/"}
            )

        with pytest.raises(MetaLostResponse, match="cross-host redirect"):
            await _adapter(handler).publish(REF, "ctr-1")

    async def test_a_5xx_and_a_non_json_answer_are_lost_responses(self):
        def five(request):
            return httpx.Response(503, json={"error": {"message": "down", "code": 2}})

        def html(request):
            return httpx.Response(200, text="<html>")

        def deep(request):
            """Nested deeper than the parser follows."""
            return httpx.Response(200, content=b"[" * 100_000 + b"]" * 100_000)

        with pytest.raises(MetaLostResponse):
            await _adapter(five).publish(REF, "ctr-1")
        with pytest.raises(MetaLostResponse):
            await _adapter(html).publish(REF, "ctr-1")
        with pytest.raises(MetaLostResponse, match="non-JSON answer"):
            await _adapter(deep).publish(REF, "ctr-1")

    async def test_an_answer_without_an_id_is_a_lost_response(self):
        def handler(request):
            return httpx.Response(200, json={"ok": True})

        with pytest.raises(MetaLostResponse):
            await _adapter(handler).create_container(
                REF, media_url="u", media_kind="image"
            )

    async def test_a_dead_credential_is_the_retryable_oauth_error(self):
        def handler(request):  # pragma: no cover — never reached
            raise AssertionError("no call without a token")

        with pytest.raises(MetaRetryableError) as info:
            await _adapter(handler, token=None).create_container(
                REF, media_url="u", media_kind="image"
            )
        assert (
            info.value.code == OAUTH_ERROR_CODE and "connect" in str(info.value).lower()
        )

    async def test_usage_tolerates_an_object_shaped_data_field(self):
        def handler(request):
            return httpx.Response(
                200, json={"data": {"quota_usage": "7", "config": {"quota_total": 25}}}
            )

        assert await _adapter(handler).usage(REF) == {
            "quota_usage": 7,
            "quota_total": 25,
        }


class TestTheLedgerKeepsMetasWord:
    """The typed error carries Meta's whole answer — subcode, user title and
    message, trace id, HTTP status — with the token scrubbed from every
    field."""

    @pytest.mark.asyncio
    async def test_an_error_answer_keeps_metas_whole_word(self):
        def handler(request):
            return httpx.Response(
                400,
                json={
                    "error": {
                        "message": f"Only photo or video can be accepted. {TOKEN}",
                        "type": "OAuthException",
                        "code": 9004,
                        "error_subcode": 2207052,
                        "is_transient": False,
                        "error_user_title": "Media fetch failed",
                        "error_user_msg": f"The media could not be fetched {TOKEN}",
                        "fbtrace_id": "AbCdEf123",
                    }
                },
            )

        with pytest.raises(MetaTerminalError) as info:
            await _adapter(handler).create_container(
                REF, media_url="u", media_kind="image"
            )
        exc = info.value
        assert exc.code == 9004 and exc.subcode == 2207052
        assert exc.detail["error_subcode"] == 2207052
        assert exc.detail["error_user_title"] == "Media fetch failed"
        assert exc.detail["error_user_msg"].startswith("The media could not be fetched")
        assert exc.detail["fbtrace_id"] == "AbCdEf123"
        assert exc.detail["http_status"] == 400
        assert TOKEN not in str(exc.detail) and TOKEN not in str(exc)

    @pytest.mark.parametrize(
        ("body", "code"),
        [
            pytest.param(b'{"error": {"code": 4}}', 4, id="a-code"),
            pytest.param(b'{"error": {"code": Infinity}}', 0, id="an-infinite-code"),
        ],
    )
    @pytest.mark.asyncio
    async def test_a_bare_error_answer_still_types_with_an_empty_detail(
        self, body, code
    ):
        def handler(request):
            return httpx.Response(400, content=body)

        with pytest.raises(MetaRetryableError) as info:
            await _adapter(handler).create_container(
                REF, media_url="u", media_kind="image"
            )
        assert info.value.code == code
        assert info.value.subcode is None
        assert info.value.detail["http_status"] == 400
        assert info.value.detail["fbtrace_id"] is None
        assert not says_no(info.value)

    @pytest.mark.asyncio
    async def test_metas_text_is_capped_and_scrubbed_before_the_ledger(self):
        """NUL would make PostgreSQL refuse the jsonb inside the retry's own
        transaction; a signed Cloudinary url does not expire, inside a link or
        out of one; a message is bounded like `last_error`'s."""
        from src.services.target.refusal_evidence import TEXT_LIMIT

        long_msg = "x" * (TEXT_LIMIT + 200)

        def handler(request):
            return httpx.Response(
                400,
                json={
                    "error": {
                        "message": (
                            "bad\x00url https://h/image/authenticated/s--AbC12_-x--/v1/f.jpg"
                            f" or h/image/authenticated/s--DeF34_-y--/v1/f.jpg {TOKEN}"
                        ),
                        "code": 9004,
                        "error_subcode": "2207052",
                        "error_user_msg": long_msg,
                        "fbtrace_id": f"tr\x00ace{TOKEN}",
                        "is_transient": True,
                    }
                },
            )

        with pytest.raises(MetaTerminalError) as info:
            await _adapter(handler).create_container(
                REF, media_url="u", media_kind="image"
            )
        exc = info.value
        assert exc.subcode == 2207052, "a decimal string subcode still types"
        assert "\x00" not in str(exc) and TOKEN not in str(exc)
        assert "s--AbC12_-x--" not in str(exc) and "s--DeF34_-y--" not in str(exc)
        assert "badurl <link h> or h/image/authenticated/s--<SIG>--/v1/f.jpg" in str(
            exc
        )
        assert exc.detail["error_user_msg"] == "x" * TEXT_LIMIT
        assert exc.detail["fbtrace_id"] == "trace<token>"
        assert exc.detail["is_transient"] is True


#: Provider text holding what the scrub keeps out beyond the configured token:
#: a token parameter, whatever value it carries, and a signed provider file
#: link (`SIGNED`), said as its host alone.
PROVIDER_TEXT = f"refused access_token=IGQ-another-fake-token for {SIGNED} {TOKEN}"
SCRUBBED = "refused access_token=<token> for <link scontent-test.fbcdn.net> <token>"
#: What reaches no ledger field and no log line: the other token's value,
#: every piece of the link but its host (its expiry too), and the token.
KEPT_OUT = ("IGQ-another-fake-token", *SIGNED_PARTS, "6A1B2C3D", TOKEN)


def _kept_out(text) -> list:
    """The parts of `KEPT_OUT` that *text* still holds."""
    return [part for part in KEPT_OUT if part in str(text)]


class TestEveryTextTheAdapterWritesIsScrubbed:
    """Every text the adapter hands the ledger, and a dead container's log
    line, passes the one provider-text scrub (`refusal_evidence.scrub_text`):
    a token parameter loses its value whatever it holds, and a signed link is
    said as its host alone."""

    async def test_every_text_field_of_an_error_answer(self):
        def handler(request):
            return httpx.Response(
                400,
                json={
                    "error": {
                        "message": PROVIDER_TEXT,
                        "code": 9004,
                        "error_user_title": PROVIDER_TEXT,
                        "error_user_msg": PROVIDER_TEXT,
                        "fbtrace_id": PROVIDER_TEXT,
                    }
                },
            )

        with pytest.raises(MetaTerminalError) as info:
            await _adapter(handler).create_container(
                REF, media_url="u", media_kind="image"
            )
        exc = info.value
        for field in ("error_user_title", "error_user_msg", "fbtrace_id"):
            assert exc.detail[field] == SCRUBBED, field
        assert SCRUBBED in str(exc)
        assert _kept_out(exc) == [] and _kept_out(exc.detail) == []

    async def test_a_dead_containers_status_and_its_log_line(self, caplog):
        def handler(request):
            return httpx.Response(
                200, json={"status_code": "ERROR", "status": PROVIDER_TEXT}
            )

        name = "src.services.target.instagram_graph"
        with caplog.at_level(logging.WARNING, logger=name):
            dead = await _adapter(handler).container_status(
                "dead", provider_account_ref=REF
            )
        assert dead == "ERROR" and dead.reason == SCRUBBED
        logged = [r.getMessage() for r in caplog.records if r.name == name]
        assert len(logged) == 1 and SCRUBBED in logged[0]
        assert _kept_out(logged) == []

    @pytest.mark.parametrize("answer", ["transport-fault", "server-error"])
    async def test_a_lost_answers_text(self, answer):
        def handler(request):
            if answer == "transport-fault":
                raise httpx.ConnectError(PROVIDER_TEXT)
            return httpx.Response(
                503, json={"error": {"message": PROVIDER_TEXT, "code": 2}}
            )

        with pytest.raises(MetaLostResponse) as info:
            await _adapter(handler).publish(REF, "ctr-1")
        assert SCRUBBED in str(info.value) and _kept_out(info.value) == []

    async def test_a_refused_egress_text(self, monkeypatch):
        async def refused(*args, **kwargs):
            raise EgressRefused(PROVIDER_TEXT)

        def handler(request):  # pragma: no cover — the floor never calls it
            raise AssertionError("refused calls do not reach the transport")

        monkeypatch.setattr(egress, "request", refused)
        with pytest.raises(MetaRetryableError) as info:
            await _adapter(handler).publish(REF, "ctr-1")
        assert info.value.code == 0
        assert SCRUBBED in str(info.value) and _kept_out(info.value) == []
