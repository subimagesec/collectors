import http.server
import json
import threading

import pytest
from fakes import CANARY, SERVER, FakeServer, token

from github_enterprise_server_collector import github

PROXY = "https://proxy.example.invalid/ghes"


def collect(server, **kwargs):
    client = github.Client(
        f"{SERVER}/api/v3", CANARY, transport=server, sleep=lambda seconds: None
    )
    return github.collect(client, **kwargs)


def test_snapshot_keeps_metadata_and_never_token_material():
    snapshot = collect(FakeServer([token(1)]))

    assert snapshot["server_url"] == SERVER
    assert snapshot["personal_access_tokens"] == [
        {
            "id": 1,
            "note": "deploy script",
            "scopes": ["admin:org", "repo"],
            "created_at": "2026-01-02T03:04:05Z",
            "expires_at": None,
            "owner": {"login": "octocat", "html_url": f"{SERVER}/octocat"},
        }
    ]
    assert CANARY not in json.dumps(snapshot)


def test_every_page_is_read_and_a_token_seen_twice_is_kept_once():
    tokens = [token(i) for i in range(1, 251)]
    tokens.insert(100, token(100))
    server = FakeServer(tokens)

    snapshot = collect(server)

    ids = [t["id"] for t in snapshot["personal_access_tokens"]]
    assert ids == list(range(1, 251))
    pages = [url for url, _ in server.requests if "/admin/tokens" in url]
    assert len(pages) == 3


def test_a_server_that_caps_the_page_size_is_read_to_the_last_page():
    server = FakeServer([token(i) for i in range(1, 86)], page_size=30, links=True)

    snapshot = collect(server)

    assert len(snapshot["personal_access_tokens"]) == 85
    assert all(url.startswith(SERVER) for url, _ in server.requests)


def test_notes_are_left_out_on_request():
    snapshot = collect(FakeServer([token(1)]), include_notes=False)

    assert snapshot["personal_access_tokens"][0]["note"] is None


def test_token_of_a_deleted_user_has_no_owner():
    snapshot = collect(FakeServer([token(1, user=None)]))

    assert snapshot["personal_access_tokens"][0]["owner"] is None


def test_a_token_that_is_not_a_site_administrator_is_refused():
    server = FakeServer([token(1)], viewer={"login": "dev", "site_admin": False})

    with pytest.raises(github.CollectorError, match="site administrator"):
        collect(server)


def test_a_token_without_the_site_admin_scope_is_refused():
    with pytest.raises(github.CollectorError, match="site_admin scope"):
        collect(FakeServer([token(1)], scopes="repo, read:org"))


def test_extra_token_scopes_are_reported():
    warnings = []

    collect(FakeServer([token(1)], scopes="site_admin, repo"), warn=warnings.append)

    assert warnings == [
        "The token has scopes the collector doesn't need: repo. "
        "Use a token with only site_admin."
    ]


def test_the_scope_warning_never_repeats_unrecognized_header_text():
    warnings = []

    collect(
        FakeServer([token(1)], scopes=f"site_admin, {CANARY}"), warn=warnings.append
    )

    assert len(warnings) == 1
    assert CANARY not in warnings[0]


@pytest.mark.parametrize(
    "failure",
    [
        (429, {"Retry-After": "1"}, b""),
        (403, {"Retry-After": "1"}, b""),
        (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "0"}, b""),
    ],
)
def test_a_rate_limited_page_is_retried(failure):
    server = FakeServer([token(1)])
    server.failures["/admin/tokens"] = [failure]

    snapshot = collect(server)

    assert len(snapshot["personal_access_tokens"]) == 1


def test_a_rate_limit_without_timing_waits_a_minute():
    server = FakeServer([token(1)])
    server.failures["/admin/tokens"] = [(429, {}, b"")]
    sleeps = []
    client = github.Client(
        f"{SERVER}/api/v3", CANARY, transport=server, sleep=sleeps.append
    )

    github.collect(client)

    assert sleeps == [60.0]


def test_a_long_rate_limit_stops_the_run_instead_of_retrying_early():
    server = FakeServer([token(1)])
    server.failures["/admin/tokens"] = [(429, {"Retry-After": "600"}, b"")]

    with pytest.raises(github.CollectorError, match="wait 600 seconds"):
        collect(server)


def test_a_persistent_rate_limit_is_not_reported_as_a_missing_scope():
    server = FakeServer([token(1)])
    server.failures["/admin/tokens"] = [(403, {"Retry-After": "1"}, b"")] * 4

    with pytest.raises(github.CollectorError, match="rate limiting"):
        collect(server)


@pytest.mark.parametrize("status", [403, 404])
def test_a_refused_token_list_names_the_token_requirement(status):
    server = FakeServer([token(1)])
    server.failures["/admin/tokens"] = [(status, {}, CANARY.encode())]

    with pytest.raises(github.CollectorError, match="site_admin scope") as raised:
        collect(server)

    assert CANARY not in str(raised.value)


def test_a_proxy_at_another_address_keeps_the_server_url():
    server = FakeServer([token(1)])
    client = github.Client(f"{PROXY}/api/v3", CANARY, transport=server)

    snapshot = github.collect(client)

    assert {url.split("/api/v3")[0] for url, _ in server.requests} == {PROXY}
    assert snapshot["server_url"] == SERVER
    assert snapshot["personal_access_tokens"][0]["owner"]["html_url"] == (
        f"{SERVER}/octocat"
    )


def test_a_proxy_refusal_names_the_proxy_and_the_path():
    server = FakeServer([token(1)])

    def proxy(url, headers):
        if "/admin/tokens" in url:
            return 403, {"Content-Type": "text/html"}, CANARY.encode()
        return server(url, headers)

    client = github.Client(f"{PROXY}/api/v3", CANARY, transport=proxy)

    with pytest.raises(github.CollectorError) as raised:
        github.collect(client)

    message = str(raised.value)
    assert "proxy.example.invalid" in message
    assert "/ghes/api/v3/admin/tokens" in message
    assert "site_admin" not in message
    assert CANARY not in message


@pytest.mark.parametrize(
    "record",
    [
        token(0),
        token(1, scopes=CANARY),
        token(1, created_at="yesterday"),
        token(1, created_at="2026-01-02T03:04:05"),
        token(1, user={"login": "octocat"}),
        token(
            1, user={"login": "octocat", "html_url": "https://other.invalid/octocat"}
        ),
        token(1, user={"login": "octocat", "html_url": f"{SERVER}/octocat?tab=1"}),
        {key: value for key, value in token(1).items() if key != "expires_at"},
        CANARY,
    ],
)
def test_a_malformed_record_fails_the_run_without_echoing_it(record):
    with pytest.raises(github.CollectorError) as raised:
        collect(FakeServer([record]))

    assert CANARY not in str(raised.value)


def test_the_token_is_sent_only_in_the_authorization_header():
    server = FakeServer([token(1)])

    collect(server)

    for url, headers in server.requests:
        assert CANARY not in url
        assert headers["Authorization"] == f"Bearer {CANARY}"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://ghes.example.invalid", f"{SERVER}/api/v3"),
        ("https://ghes.example.invalid/", f"{SERVER}/api/v3"),
        ("https://ghes.example.invalid/api/v3/", f"{SERVER}/api/v3"),
        ("https://ghes.example.invalid/api", f"{SERVER}/api/v3"),
        ("https://ghes.example.invalid/api/graphql", f"{SERVER}/api/v3"),
        (PROXY, f"{PROXY}/api/v3"),
        (f"{PROXY}/api/graphql", f"{PROXY}/api/v3"),
    ],
)
def test_api_base_url_accepts_the_instance_or_its_api(value, expected):
    assert github.api_base_url(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "http://ghes.example.invalid",
        "https://user:pass@ghes.example.invalid",
        "https://ghes.example.invalid?x=1",
        "ghes.example.invalid",
    ],
)
def test_api_base_url_rejects_unsafe_urls(value):
    with pytest.raises(github.CollectorError):
        github.api_base_url(value)


def test_a_redirect_is_not_followed(monkeypatch):
    requested = []

    class Redirect(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            requested.append((self.path, self.headers.get("Authorization")))
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.end_headers()

        def log_message(self, *args):
            pass

    for variable in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.delenv(variable, raising=False)
    server = http.server.HTTPServer(("127.0.0.1", 0), Redirect)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        status, _, _ = github.urllib_transport(
            f"http://127.0.0.1:{server.server_port}/api/v3/user",
            {"Authorization": f"Bearer {CANARY}"},
        )
    finally:
        server.shutdown()

    assert status == 302
    assert requested == [("/api/v3/user", f"Bearer {CANARY}")]
