"""python -m tests.owner_reads.demo owner --help. No listeners or configured endpoints."""

import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path

from src.api.routes.owner_reads import VERSION
from src.services.target.owner_reads import CATALOG
from storydump_cli.commands.owner import owner_command
from storydump_cli.main import Cli, Runtime
from tests.owner_reads.fixture import Fixture, ORIGIN, PROFILES


def cli(fixture, argv):
    tools = [
        {
            "name": op.name,
            "description": op.description,
            "inputSchema": op.inputs.model_json_schema(),
        }
        for op in CATALOG
    ]
    root = Cli(
        "storydump", commands={"owner": owner_command(tools, PROFILES, fixture.post)}
    )
    return root.main(args=argv, standalone_mode=False, obj=Runtime(Path("."), ORIGIN))


def proof(fixture, transcript=None):
    result = {}
    for alias, ref in PROFILES.items():
        init = fixture.rpc(
            "initialize",
            {
                "protocolVersion": VERSION,
                "capabilities": {},
                "clientInfo": {"name": "fixture", "version": "1"},
            },
            alias,
        )
        assert init.json()["result"]["protocolVersion"] == VERSION
        listed = fixture.rpc("tools/list", alias=alias).json()["result"]["tools"]
        assert [t["name"] for t in listed] == [op.name for op in CATALOG]
        if transcript is not None:
            transcript[alias] = {
                "initialize": init.json(),
                "tools/list": listed,
                "calls": [],
            }
        result[alias] = {}
        for tool in listed:
            name = tool["name"]
            argv = ["owner", name, "--workspace", alias, "--json"]
            with redirect_stdout(io.StringIO()) as output:
                code = cli(fixture, argv)
            assert code == 0, output.getvalue()
            answer = json.loads(output.getvalue())
            params = {"name": name, "arguments": {"workspace": ref}}
            call = fixture.rpc("tools/call", params, alias)
            assert answer == call.json()["result"]["structuredContent"]
            if transcript is not None:
                transcript[alias]["calls"].append(
                    {
                        "argv": argv,
                        "exit": code,
                        "cli": answer,
                        "tools/call": params,
                        "mcp": call.json(),
                    }
                )
            result[alias][name] = answer
    return result


if __name__ == "__main__":
    fixture = Fixture()
    if sys.argv[1:] == ["proof"]:
        print(json.dumps(proof(fixture), indent=2))
    elif sys.argv[1:] == ["transcript"]:
        evidence = {}
        proof(fixture, evidence)
        print(
            json.dumps(
                {
                    "exchanges": evidence,
                    "executor_trace": fixture.trace,
                    "history": fixture.history,
                },
                indent=2,
            )
        )
    else:
        sys.exit(cli(fixture, sys.argv[1:]))
