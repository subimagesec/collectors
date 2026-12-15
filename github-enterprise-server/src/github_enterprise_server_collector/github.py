from __future__ import annotations

import json
import re
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit
from uuid import uuid4

from github_enterprise_server_collector import __version__

COLLECTOR_NAME = "subimage-collector-github-enterprise-server"
PAGE_SIZE = 100
MAX_PAGES = 10_000
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
_RETRY_STATUSES = frozenset({429, 502, 503, 504})
_MAX_ATTEMPTS = 4
_MAX_RETRY_DELAY = 60.0
_LINK_RELATION = re.compile(r';\s*rel\s*=\s*(?:"([^"]*)"|([^\s;,]+))', re.IGNORECASE)
_ERROR_BODY_BYTES = 64 * 1024
_GITHUB_DOCS_HOSTS = frozenset({"docs.github.com", "developer.github.com"})
_TOKEN_FIELDS = frozenset({"id", "scopes", "created_at", "expires_at", "user"})
# Every answer from GitHub Enterprise Server carries one of these; a proxy or
# firewall that refuses a request on its own sends neither.
_GITHUB_RESPONSE_HEADERS = ("x-github-request-id", "x-github-enterprise-version")

Response = tuple[int, Mapping[str, str], bytes]
Transport = Callable[[str, Mapping[str, str]], Response]


class CollectorError(Exception):
    pass


def api_base_url(url: str) -> str:
    parsed = urlsplit(url.strip())
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or "@" in parsed.netloc
        or parsed.query
        or parsed.fragment
    ):
        raise CollectorError(
            "Use the https:// URL of the GitHub Enterprise Server instance, "
            "without credentials, a query, or a fragment."
        )
    # The GraphQL endpoint is accepted too, so an address copied from a GitHub
    # integration's settings works as is. A proxy's path prefix stays.
    path = parsed.path.rstrip("/").removesuffix("/graphql")
    if not path.endswith("/api/v3"):
        path = f"{path}/v3" if path.endswith("/api") else f"{path}/api/v3"
    return urlunsplit(("https", parsed.netloc, path, "", ""))


class _RejectRedirect(urllib.request.HTTPRedirectHandler):
    # A redirect could forward the site administrator's token to another host.
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def urllib_transport(url: str, headers: Mapping[str, str]) -> Response:
    opener = urllib.request.build_opener(
        _RejectRedirect(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
    )
    request = urllib.request.Request(url, headers=dict(headers), method="GET")
    try:
        with opener.open(request, timeout=60) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise CollectorError(
                    "A GitHub Enterprise Server response is too large."
                )
            return response.status, _header_fields(response.headers), body
    except urllib.error.HTTPError as error:
        # Read only to tell GitHub's own refusals from a proxy's; never logged.
        try:
            body = error.read(_ERROR_BODY_BYTES)
        except OSError:
            body = b""
        return error.code, _header_fields(error.headers), body
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        rejected = getattr(error, "reason", error)
        if isinstance(rejected, ssl.SSLCertVerificationError):
            # Python 3.13 also rejects certificates that break RFC 5280, such
            # as a CA without key usage, so the reason is worth showing.
            raise CollectorError(
                "The GitHub Enterprise Server certificate failed verification: "
                f"{rejected.verify_message}. If a private CA issued it, set "
                "SSL_CERT_FILE to a bundle with that CA; otherwise check the "
                "certificate and the URL's hostname."
            ) from None
        raise CollectorError(
            "Could not reach the GitHub Enterprise Server API. Check the URL, "
            "network access, proxy settings, and TLS trust (SSL_CERT_FILE)."
        ) from None


def _header_fields(message: Any) -> dict[str, str]:
    # A header sent in several fields, such as Link, is one comma-separated list.
    if message is None:
        return {}
    fields: dict[str, str] = {}
    for name in message.keys():
        fields.setdefault(name.lower(), ", ".join(message.get_all(name)))
    return fields


class Client:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        transport: Transport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._base_url = base_url
        self._headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": f"{COLLECTOR_NAME}/{__version__}",
        }
        self._transport = transport or urllib_transport
        self._sleep = sleep

    def get(
        self, path: str, params: Mapping[str, int] | None = None
    ) -> tuple[Any, Mapping[str, str]]:
        url = f"{self._base_url}{path}"
        if params:
            url = f"{url}?{urlencode(params)}"
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            status, headers, body = self._transport(url, self._headers)
            if status == 200:
                try:
                    return json.loads(body), headers
                except ValueError:
                    raise CollectorError(
                        f"GitHub Enterprise Server returned invalid JSON for {path}."
                    ) from None
            retryable = status in _RETRY_STATUSES or _rate_limited(status, headers)
            if retryable and attempt < _MAX_ATTEMPTS:
                self._sleep(_retry_delay(status, headers, attempt))
                continue
            raise CollectorError(_status_message(url, path, status, headers, body))
        raise AssertionError("unreachable")


def _lowered(headers: Mapping[str, str]) -> dict[str, str]:
    return {key.lower(): value for key, value in headers.items()}


def _rate_limited(status: int, headers: Mapping[str, str]) -> bool:
    # GitHub reports primary and secondary rate limits as 403 as well as 429.
    lowered = _lowered(headers)
    return status in (403, 429) and (
        "retry-after" in lowered or lowered.get("x-ratelimit-remaining") == "0"
    )


def _retry_delay(status: int, headers: Mapping[str, str], attempt: int) -> float:
    lowered = _lowered(headers)
    retry_after = lowered.get("retry-after", "")
    reset = lowered.get("x-ratelimit-reset", "")
    if retry_after.isdigit():
        delay = float(retry_after)
    elif lowered.get("x-ratelimit-remaining") == "0" and reset.isdigit():
        delay = max(float(reset) - time.time(), 0.0) + 1.0
    elif status == 429:
        # GitHub asks for at least a minute when a rate limit gives no timing.
        delay = _MAX_RETRY_DELAY
    else:
        return float(2**attempt)
    if delay > _MAX_RETRY_DELAY:
        raise CollectorError(
            f"GitHub Enterprise Server asked the collector to wait {int(delay)} "
            "seconds. Run it again later."
        )
    return delay


def _answered_by_github(headers: Mapping[str, str], body: bytes) -> bool:
    lowered = _lowered(headers)
    if any(name in lowered for name in _GITHUB_RESPONSE_HEADERS):
        return True
    # A proxy that strips headers may still pass GitHub's error body through.
    try:
        error = json.loads(body)
    except ValueError:
        return False
    link = error.get("documentation_url") if isinstance(error, dict) else None
    if not isinstance(link, str):
        return False
    try:
        return urlsplit(link).hostname in _GITHUB_DOCS_HOSTS
    except ValueError:
        return False


def _status_message(
    url: str, path: str, status: int, headers: Mapping[str, str], body: bytes
) -> str:
    if status in (401, 403, 404) and not _answered_by_github(headers, body):
        # Blaming the token here would send the operator to the wrong fix.
        parts = urlsplit(url)
        return (
            f"A proxy or firewall at {parts.netloc} probably refused GET "
            f"{parts.path} with HTTP {status}: the response has neither GitHub's "
            "headers nor its error format. Let it forward that path to the server."
        )
    if _rate_limited(status, headers):
        return (
            "GitHub Enterprise Server kept rate limiting the collector. "
            "Run it again later."
        )
    if status == 401:
        return (
            "GitHub Enterprise Server rejected the token. "
            "Check that it is valid and unexpired."
        )
    if path == "/admin/tokens" and status in (403, 404):
        return (
            "The token can't list personal access tokens. Use a classic personal "
            "access token of a site administrator, with the site_admin scope."
        )
    return f"GitHub Enterprise Server returned HTTP {status} for {path}."


def collect(
    client: Client,
    *,
    include_notes: bool = True,
    warn: Callable[[str], None] = lambda message: None,
) -> dict[str, Any]:
    viewer, headers = client.get("/user")
    if not isinstance(viewer, dict) or viewer.get("site_admin") is not True:
        raise CollectorError(
            "The token doesn't belong to a site administrator. Use a classic "
            "personal access token of a site administrator, with the site_admin scope."
        )
    server_url = _origin(viewer.get("html_url"), "the token owner's profile URL")
    _check_scopes(headers, warn)

    tokens: dict[int, dict[str, Any]] = {}
    for page in range(1, MAX_PAGES + 1):
        batch, page_headers = client.get(
            "/admin/tokens", {"per_page": PAGE_SIZE, "page": page}
        )
        if not isinstance(batch, list):
            raise CollectorError(
                "GitHub Enterprise Server returned an unexpected token list."
            )
        for raw in batch:
            token = _token(raw, server_url, include_notes=include_notes)
            # A token created during the run shifts later pages, so a token can
            # appear on two pages.
            tokens[token["id"]] = token
        if not _has_next_page(page_headers, len(batch)):
            break
        if not batch:
            raise CollectorError(
                "GitHub Enterprise Server returned an empty page of tokens that "
                "points to another page."
            )
    else:
        raise CollectorError("The token list has more pages than the collector reads.")

    return {
        "schema_version": "1.0",
        "collector": {"name": COLLECTOR_NAME, "version": __version__},
        "provider": "github_enterprise_server",
        "server_url": server_url,
        "collected_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "snapshot_id": str(uuid4()),
        "status": "complete",
        "personal_access_tokens": [tokens[token_id] for token_id in sorted(tokens)],
    }


def _has_next_page(headers: Mapping[str, str], count: int) -> bool:
    # The Link header is authoritative, since a server can cap per_page below
    # what the collector asks for. Its URLs are never followed: the next request
    # goes to the configured API URL.
    link = _lowered(headers).get("link")
    if link is None:
        return count >= PAGE_SIZE
    return any(
        "next" in (quoted or bare).lower().split()
        for quoted, bare in _LINK_RELATION.findall(link)
    )


def _check_scopes(headers: Mapping[str, str], warn: Callable[[str], None]) -> None:
    header = {key.lower(): value for key, value in headers.items()}.get(
        "x-oauth-scopes"
    )
    if header is None:
        return
    scopes = {scope.strip() for scope in header.split(",") if scope.strip()}
    if "site_admin" not in scopes:
        raise CollectorError(
            "The token lacks the site_admin scope, which listing personal access "
            "tokens requires."
        )
    extra = scopes - {"site_admin"}
    if extra:
        # A count, not the names: header text never reaches the log.
        warn(
            f"The token has {len(extra)} scopes besides site_admin, which the "
            "collector doesn't need. Use a token with only site_admin."
        )


def _origin(value: Any, field: str) -> str:
    parsed = urlsplit(value) if isinstance(value, str) else None
    if (
        parsed is None
        or parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or "@" in parsed.netloc
        or parsed.query
        or parsed.fragment
    ):
        raise CollectorError(f"GitHub Enterprise Server returned an invalid {field}.")
    return urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))


def _token(raw: Any, server_url: str, *, include_notes: bool) -> dict[str, Any]:
    # A missing field must not read as a null one: a missing expires_at would
    # become a token that never expires, and a missing user an ownerless token.
    if not isinstance(raw, dict):
        raise CollectorError(
            "GitHub Enterprise Server returned an unexpected token record."
        )
    missing = sorted(_TOKEN_FIELDS - raw.keys())
    if missing:
        raise CollectorError(
            "GitHub Enterprise Server returned a token record without "
            f"{', '.join(missing)}."
        )
    token_id = raw.get("id")
    if not isinstance(token_id, int) or isinstance(token_id, bool) or token_id <= 0:
        raise CollectorError("A token record has no valid ID.")
    scopes = [] if raw["scopes"] is None else raw["scopes"]
    if not isinstance(scopes, list) or not all(isinstance(s, str) for s in scopes):
        raise CollectorError(f"Token {token_id} has malformed scopes.")
    note = raw.get("note")
    if note is not None and not isinstance(note, str):
        raise CollectorError(f"Token {token_id} has a malformed note.")
    # Only these fields leave the collector. The API also returns token
    # material (token, hashed_token, token_last_eight), which never does.
    return {
        "id": token_id,
        "note": note if include_notes else None,
        "scopes": sorted(set(scopes)),
        "created_at": _timestamp(raw.get("created_at"), token_id),
        "expires_at": _timestamp(raw.get("expires_at"), token_id),
        "owner": _owner(raw["user"], server_url, token_id),
    }


def _timestamp(value: Any, token_id: int) -> str | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise CollectorError(f"Token {token_id} has a malformed timestamp.") from None
    if parsed.tzinfo is None:
        raise CollectorError(f"Token {token_id} has a timestamp without a time zone.")
    return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _owner(raw: Any, server_url: str, token_id: int) -> dict[str, str] | None:
    # GitHub returns no user for a token whose owner was deleted.
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise CollectorError(f"Token {token_id} has a malformed owner.")
    login, html_url = raw.get("login"), raw.get("html_url")
    if not isinstance(login, str) or not login or not isinstance(html_url, str):
        raise CollectorError(f"Token {token_id} has a malformed owner.")
    # Consumers match owners to organization members by exact profile URL, so
    # it must be the owner's own profile on the same instance.
    path = urlsplit(html_url).path
    if (
        _origin(html_url, "owner profile URL") != server_url
        or "/" in login
        or path.lower() != f"/{login}".lower()
    ):
        raise CollectorError(f"Token {token_id} has a malformed owner.")
    return {"login": login, "html_url": html_url}
