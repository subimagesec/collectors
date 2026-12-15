# GitHub Enterprise Server snapshot format

[schemas/v1.json](../schemas/v1.json) defines schema version `1.0`. The [Cartography GitHub module](https://docs.cartography.dev/modules/github/index.html) and [Subimage](https://docs.subimage.io/docs/modules/github/setup#read-classic-personal-access-tokens) ingest it.

## Identity and coverage

`provider` is `github_enterprise_server`. `server_url` is the scheme and host of the token owner's profile URL, such as `https://github.example.com`. It names the instance's own web host even when the collector reaches the API through a proxy, so it matches the organization and user URLs that GitHub's GraphQL API reports. Identify a token by `(server_url, id)`.

The snapshot covers every classic personal access token that `GET /admin/tokens` returns, which is every classic token of every user on the instance. It doesn't cover fine-grained personal access tokens, OAuth app tokens, GitHub App tokens, or SSH keys.

Each record in `personal_access_tokens` has these fields:

| Field | Meaning |
| --- | --- |
| `id` | The token's authorization ID. GitHub Enterprise Cloud reports the same ID as `authorized_credential_id` in SAML credential authorizations. |
| `note` | The name that the owner gave the token, or `null`. Always `null` with `--omit-notes`. |
| `scopes` | The token's OAuth scopes, sorted and without duplicates. An empty list means the token has no scopes and can read only public data. |
| `created_at` | When the token was created, in UTC. |
| `expires_at` | When the token expires, in UTC, or `null` if it never expires. |
| `owner` | The owner's `login` and `html_url`, or `null` if GitHub returned no owner. |

The snapshot never contains the token value, its hash, its last eight characters, its fingerprint, or the OAuth app's client ID. GitHub Enterprise Server doesn't report when a classic token was last used, so the snapshot has no last-used time.

## Freshness and replacement

`status: "complete"` means that the collector read every page of the token list and validated every record. Pages are read in sequence by offset, so a token created or revoked during the run might be missing or present, and a revocation during the run can shift a still-valid token past a page boundary so that this run misses it. The collector keeps one record for a token that appears on two pages.

`collected_at` is the UTC time at which collection finished, from the collector host's clock. `snapshot_id` is a unique run identifier, not a sortable sequence. `collector.name` and `collector.version` identify the producer.

A consumer applies a snapshot this way:

1. It accepts only a complete snapshot that passes the schema, and for each `server_url` keeps the snapshot with the latest `collected_at`.
1. It replaces the instance's classic tokens as a unit, and deletes a token that is absent from the newest snapshot. Absence usually means that the token was revoked, expired, or removed, but it isn't proof: a token missed because of changes during the run reappears in the next snapshot.
1. It never deletes tokens of another `server_url`, or tokens that another source reported.

Run one collector for each instance, and write to one fixed object key. Watch the job for failures and the object for freshness: a failed run leaves the previous snapshot in place, and a consumer can't tell a stale snapshot from a quiet instance.

## Published sources and test fixtures

The fixtures in the [tests](../tests) are synthetic, with a canary token. Their shape follows these public sources:

- The [list personal access tokens endpoint](https://docs.github.com/en/enterprise-server@latest/rest/enterprise-admin/users#list-personal-access-tokens) and its [OpenAPI description](https://github.com/github/rest-api-description/tree/main/descriptions/ghes-3.17), which mark it unavailable to GitHub Apps.
- The [scopes for OAuth apps](https://docs.github.com/en/enterprise-server@latest/apps/oauth-apps/building-oauth-apps/scopes-for-oauth-apps), which describe the `site_admin` scope and the `X-OAuth-Scopes` response header.
