import http.server
import json
import shutil
import ssl
import subprocess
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


@pytest.mark.parametrize("relation", ["rel=next", 'rel="prev next"', "REL=NEXT"])
def test_every_spelling_of_a_next_link_is_followed(relation):
    server = FakeServer([token(i) for i in range(1, 86)], page_size=30)

    def spelled(url, headers):
        status, response_headers, body = server(url, headers)
        if "Link" in response_headers:
            response_headers["Link"] = response_headers["Link"].replace(
                'rel="next"', relation
            )
        return status, response_headers, body

    server.links = True
    client = github.Client(f"{SERVER}/api/v3", CANARY, transport=spelled)

    assert len(github.collect(client)["personal_access_tokens"]) == 85


def test_an_empty_page_that_points_to_another_fails_the_run():
    server = FakeServer([token(1)])
    server.failures["/admin/tokens"] = [
        (200, {"Link": f'<{SERVER}/api/v3/admin/tokens?page=2>; rel="next"'}, b"[]")
    ]

    with pytest.raises(github.CollectorError, match="empty page"):
        collect(server)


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
        "The token has 1 scopes besides site_admin, which the collector doesn't "
        "need. Use a token with only site_admin."
    ]


def test_the_scope_warning_never_repeats_unrecognized_header_text():
    warnings = []

    collect(
        FakeServer([token(1)], scopes="site_admin, synthetic_secret_1"),
        warn=warnings.append,
    )

    assert len(warnings) == 1
    assert "synthetic_secret_1" not in warnings[0]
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


def test_scopes_reported_as_null_become_an_empty_list():
    snapshot = collect(FakeServer([token(1, scopes=None)]))

    assert snapshot["personal_access_tokens"][0]["scopes"] == []


def test_a_github_error_body_behind_a_header_stripping_proxy_blames_the_token():
    server = FakeServer([token(1)])
    body = json.dumps(
        {
            "message": "Must have admin rights",
            "documentation_url": "https://docs.github.com/enterprise-server@3.23/rest",
        }
    ).encode()

    def stripping(url, headers):
        if "/admin/tokens" in url:
            return 403, {}, body
        return server(url, headers)

    client = github.Client(f"{PROXY}/api/v3", CANARY, transport=stripping)

    with pytest.raises(github.CollectorError, match="site_admin scope"):
        github.collect(client)


def test_an_unparseable_documentation_url_is_a_proxy_refusal():
    server = FakeServer([token(1)])
    body = json.dumps({"documentation_url": "https://[invalid"}).encode()

    def proxy(url, headers):
        if "/admin/tokens" in url:
            return 403, {}, body
        return server(url, headers)

    client = github.Client(f"{PROXY}/api/v3", CANARY, transport=proxy)

    with pytest.raises(github.CollectorError, match="proxy or firewall"):
        github.collect(client)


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
        token(1, user={"login": "octocat", "html_url": f"{SERVER}/octocat/"}),
        token(1, user={"login": "octocat", "html_url": f"{SERVER}/hubot"}),
        token(1, scopes=False),
        token(1, scopes=""),
        token(1, scopes={}),
        token(1, scopes=0),
        {key: value for key, value in token(1).items() if key != "expires_at"},
        CANARY,
    ],
)
def test_a_malformed_record_fails_the_run_without_echoing_it(record):
    with pytest.raises(github.CollectorError) as raised:
        collect(FakeServer([record]))

    assert CANARY not in str(raised.value)


@pytest.mark.parametrize(
    ("dropped", "named"),
    [({"expires_at"}, "expires_at"), ({"user", "expires_at"}, "expires_at, user")],
)
def test_a_record_missing_a_field_names_the_field(dropped, named):
    record = {key: value for key, value in token(1).items() if key not in dropped}

    with pytest.raises(github.CollectorError, match=f"without {named}\\.$"):
        collect(FakeServer([record]))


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


def _serve(handler, monkeypatch):
    for variable in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.delenv(variable, raising=False)
    server = http.server.HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_link_fields_sent_separately_are_read_together(monkeypatch):
    class SplitLink(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header(
                "Link", f'<{SERVER}/api/v3/admin/tokens?page=1>; rel="prev"'
            )
            self.send_header(
                "Link", f'<{SERVER}/api/v3/admin/tokens?page=3>; rel="next"'
            )
            self.end_headers()
            self.wfile.write(b"[]")

        def log_message(self, *args):
            pass

    server = _serve(SplitLink, monkeypatch)
    try:
        _, headers, _ = github.urllib_transport(
            f"http://127.0.0.1:{server.server_port}/api/v3/admin/tokens", {}
        )
    finally:
        server.shutdown()

    assert github._has_next_page(headers, 0)


def test_an_error_body_is_kept_for_diagnosis(monkeypatch):
    class Refuse(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b'{"documentation_url": "https://docs.github.com/rest"}')

        def log_message(self, *args):
            pass

    server = _serve(Refuse, monkeypatch)
    try:
        status, _, body = github.urllib_transport(
            f"http://127.0.0.1:{server.server_port}/api/v3/admin/tokens", {}
        )
    finally:
        server.shutdown()

    assert status == 403
    assert json.loads(body) == {"documentation_url": "https://docs.github.com/rest"}


def test_an_untrusted_certificate_names_the_reason(monkeypatch, tmp_path):
    if not shutil.which("openssl"):
        pytest.skip("needs the openssl command")
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            key,
            "-out",
            cert,
        ],
        check=True,
        capture_output=True,
    )

    class Ok(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    server = _serve(Ok, monkeypatch)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    try:
        with pytest.raises(github.CollectorError) as raised:
            github.urllib_transport(f"https://127.0.0.1:{server.server_port}/", {})
    finally:
        server.shutdown()

    assert "failed verification: self-signed certificate" in str(raised.value)
