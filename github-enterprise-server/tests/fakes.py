import json
from urllib.parse import parse_qs, urlsplit

SERVER = "https://ghes.example.invalid"
CANARY = "synthetic-secret-must-not-leave-process"


def user(login, **extra):
    return {
        "login": login,
        "id": 7,
        "html_url": f"{SERVER}/{login}",
        "url": f"{SERVER}/api/v3/users/{login}",
        "site_admin": False,
        **extra,
    }


def token(token_id, login="octocat", **extra):
    return {
        "id": token_id,
        "url": f"{SERVER}/api/v3/authorizations/{token_id}",
        "app": {"name": "Personal access token", "url": CANARY, "client_id": CANARY},
        "token": CANARY,
        "hashed_token": CANARY,
        "token_last_eight": CANARY,
        "fingerprint": CANARY,
        "note": "deploy script",
        "note_url": CANARY,
        "created_at": "2026-01-02T03:04:05Z",
        "updated_at": "2026-01-02T03:04:05Z",
        "expires_at": None,
        "scopes": ["repo", "admin:org", "repo"],
        "user": user(login),
        **extra,
    }


class FakeServer:
    """A GitHub Enterprise Server API that serves /user and paged /admin/tokens."""

    def __init__(
        self, tokens, *, scopes="site_admin", viewer=None, page_size=100, links=False
    ):
        self.tokens = tokens
        self.scopes = scopes
        self.viewer = viewer or user("site-admin", site_admin=True)
        self.page_size = page_size
        self.links = links
        self.requests = []
        self.failures = {}

    def __call__(self, url, headers):
        self.requests.append((url, dict(headers)))
        parsed = urlsplit(url)
        path = parsed.path.partition("/api/v3")[2]
        status, headers, body = self._respond(parsed, path)
        return status, {"X-GitHub-Request-Id": "0000:0000", **headers}, body

    def _respond(self, parsed, path):
        if self.failures.get(path):
            return self.failures[path].pop(0)
        if path == "/user":
            response_headers = {"Content-Type": "application/json"}
            if self.scopes is not None:
                response_headers["X-OAuth-Scopes"] = self.scopes
            return 200, response_headers, json.dumps(self.viewer).encode()
        if path == "/admin/tokens":
            query = parse_qs(parsed.query)
            page = int(query["page"][0])
            per_page = min(int(query["per_page"][0]), self.page_size)
            batch = self.tokens[(page - 1) * per_page : page * per_page]
            response_headers = {}
            if self.links and page * per_page < len(self.tokens):
                response_headers["Link"] = (
                    f'<{CANARY}/api/v3/admin/tokens?page={page + 1}>; rel="next"'
                )
            return 200, response_headers, json.dumps(batch).encode()
        return 404, {}, b""
