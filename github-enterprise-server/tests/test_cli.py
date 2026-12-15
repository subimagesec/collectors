import json
from pathlib import Path

import pytest
from fakes import CANARY, FakeServer, token
from jsonschema import Draft202012Validator, FormatChecker

from github_enterprise_server_collector import cli, github

SCHEMA = json.loads((Path(__file__).parents[1] / "schemas/v1.json").read_text())


@pytest.fixture
def server(monkeypatch):
    fake = FakeServer([token(1), token(2, user=None, note=None)])
    monkeypatch.setattr(github, "urllib_transport", fake)
    monkeypatch.setenv(cli.TOKEN_VARIABLE, CANARY)
    return fake


def run(tmp_path, *extra):
    output = tmp_path / "snapshot.json"
    status = cli.main(
        [
            "--server-url",
            "https://ghes.example.invalid",
            "--output",
            str(output),
            *extra,
        ]
    )
    return status, output


def test_published_snapshot_matches_the_schema_and_holds_no_secret(
    server, tmp_path, capsys
):
    status, output = run(tmp_path)

    assert status == 0
    snapshot = json.loads(output.read_text())
    Draft202012Validator(SCHEMA, format_checker=FormatChecker()).validate(snapshot)
    assert len(snapshot["personal_access_tokens"]) == 2
    assert CANARY not in output.read_text()
    assert CANARY not in "".join(capsys.readouterr())


def test_omit_notes_publishes_no_notes(server, tmp_path):
    status, output = run(tmp_path, "--omit-notes")

    assert status == 0
    tokens = json.loads(output.read_text())["personal_access_tokens"]
    assert [t["note"] for t in tokens] == [None, None]


def test_a_failed_run_leaves_the_previous_snapshot(server, tmp_path, capsys):
    (tmp_path / "snapshot.json").write_text("previous snapshot")
    server.failures["/admin/tokens"] = [(500, {}, CANARY.encode())]

    status, output = run(tmp_path)

    assert status == 1
    assert output.read_text() == "previous snapshot"
    assert CANARY not in "".join(capsys.readouterr())


def test_a_missing_token_is_reported(server, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(cli.TOKEN_VARIABLE)

    status, output = run(tmp_path)

    assert status == 1
    assert not output.exists()
    assert cli.TOKEN_VARIABLE in capsys.readouterr().err


def test_an_unexpected_error_suppresses_its_details(
    server, tmp_path, monkeypatch, capsys
):
    def explode(*args, **kwargs):
        raise RuntimeError(CANARY)

    monkeypatch.setattr(cli, "collect", explode)

    status, _ = run(tmp_path)

    assert status == 1
    assert CANARY not in "".join(capsys.readouterr())
