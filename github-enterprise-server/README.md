# GitHub Enterprise Server collector

A customer-run collector that exports a JSON snapshot of every classic personal access token on a GitHub Enterprise Server instance: its owner, scopes, note, creation time, and expiration. It never exports a token value or a token hash.

GitHub Enterprise Server lists classic personal access tokens only through the site administrator endpoint [`GET /admin/tokens`](https://docs.github.com/en/enterprise-server@latest/rest/enterprise-admin/users#list-personal-access-tokens). GitHub Apps can't call it, and organization owners can't list the classic tokens of their members. The collector runs where you control a site administrator's token, so that token never leaves your network. It publishes only to the local file, S3 object, or Google Cloud Storage object that you select. [Cartography](https://docs.cartography.dev/modules/github/index.html) and [Subimage](https://subimage.io) ingest the snapshot as `GitHubPersonalAccessToken` nodes.

## Create the token

The collector needs a classic personal access token that belongs to a site administrator and has only the `site_admin` scope. To create it, follow these steps:

1. Sign in to GitHub Enterprise Server as a site administrator. Use a dedicated service user if your policy allows one.
1. Go to **Settings** > **Developer settings** > **Personal access tokens** > **Tokens (classic)**, and then click **Generate new token**.
1. Select only the **site_admin** scope, set an expiration that matches your rotation policy, and then click **Generate token**.
1. Store the token in your secret manager. Don't write it to a file or a shell history.

The `site_admin` scope grants full administrative access to the instance, including the ability to create impersonation tokens. Run the collector in an isolated environment, restrict who can read the secret and who can change the job, and rotate the token on a schedule. The collector warns when the token has more scopes than `site_admin`, and refuses a token that isn't a site administrator's.

## Run locally

You need Python 3.12 or later and [uv](https://docs.astral.sh/uv/). Inject the token through your approved secret-handling method:

```sh
git clone https://github.com/subimagesec/collectors.git
cd collectors/github-enterprise-server
uv sync --frozen
mkdir -p output

export GHES_SITE_ADMIN_TOKEN="$(your-secret-manager read ghes-collector-token)"
uv run github-enterprise-server-collector \
  --server-url https://github.example.com \
  --output output/github-enterprise-server.json
```

Replace `https://github.example.com` with the URL that you use to reach the instance. The collector also accepts the instance's REST root (`/api/v3`) or GraphQL endpoint (`/api/graphql`), so an address copied from another GitHub integration's settings works as is.

If a proxy fronts the instance, use the proxy's URL and keep its path prefix, for example `https://proxy.example.com/ghe`. The proxy must forward `GET /api/v3/user` and `GET /api/v3/admin/tokens` under that prefix. When it refuses one, the collector names the proxy's host and the refused path. The snapshot's `server_url` is still the instance's own web address, which the collector reads from GitHub, so consumers match it to the instance's organizations without any extra setting.

The collector trusts the system certificate store. If the instance uses a private certificate authority, set `SSL_CERT_FILE` to a bundle that includes it. The container image runs Python 3.13, which also rejects certificates that don't follow RFC 5280, such as a CA certificate without a key usage extension. If verification fails, the error names the reason. The collector honors `HTTPS_PROXY` and refuses redirects, so the token reaches only the URL that you configure.

To upload with the cloud SDK's credential chain, install an extra and pass a bucket URL:

```sh
uv sync --frozen --extra aws
uv run github-enterprise-server-collector \
  --server-url https://github.example.com \
  --output s3://example-collector-snapshots/github-enterprise-server/snapshot.json
```

For Google Cloud Storage, install `--extra gcp` and use a `gs://` URL.

## What the snapshot contains

- One record for each classic personal access token on the instance, with its ID, note, scopes, creation time, expiration, and owner's login and profile URL. The [format](docs/format.md) and the [JSON schema](schemas/v1.json) define the contract.
- No token value, token hash, last eight characters, or fingerprint. `GET /admin/tokens` returns some of these fields, and the collector drops them before it builds the snapshot.
- Token notes, which are free text that users write. To leave them out, pass `--omit-notes`.
- No last-used time, because GitHub Enterprise Server doesn't report one for classic tokens.

A failed run publishes nothing and leaves the previous snapshot in place. A successful run replaces the output with one complete snapshot.

## Run in a container

The image bundles the collector and both cloud upload dependencies, and runs as UID `10001`:

```sh
docker build -t github-enterprise-server-collector:local .
docker run --rm github-enterprise-server-collector:local --help
```

Releases publish AMD64 and ARM64 images to `ghcr.io/subimagesec/collectors/github-enterprise-server`, tagged with the version. Pin the image by digest in a scheduled deployment, or mirror it to a registry that you control.

## Schedule collection

Run the collector once a day. Choose an example:

| Runtime | Output | Example |
| --- | --- | --- |
| Cloud Run job and Cloud Scheduler | GCS | [Terraform](examples/cloud-run/README.md) |
| Kubernetes CronJob | S3 or GCS | [Manifest](examples/kubernetes/README.md) |

The job needs outbound HTTPS to the instance and to the bucket, and accepts no inbound traffic.

## Use with Subimage

[Subimage](https://subimage.io) reads the snapshot from your bucket on each GitHub sync. It loads each token whose owner is a member of a synced organization, and links the token to those organizations; tokens of other users, and tokens without an owner, aren't loaded. To connect it, follow these steps:

1. Create the token and deploy a scheduled example, as described earlier.
1. Give Subimage read access to the snapshot:
   - **GCS**: in the Cloud Run example, add the principal that Subimage reads as to `snapshot_readers`. That's the **GCP** module's service account (`serviceAccount:SERVICE_ACCOUNT_EMAIL`) or Workload Identity Federation principal (`principalSet://...`). When Subimage runs on GKE in your own project and the **GCP** module holds no key or Workload Identity Federation settings, it's `serviceAccount:si-INSTALL_ID-github@PROJECT_ID.iam.gserviceaccount.com`, which the GitHub module settings show. This grants read access to the whole snapshot bucket.
   - **S3**: create the read-only `SubImageGitHubTokenSnapshotRole` that the Subimage setup guide describes, with the trust policy for where your Subimage deployment runs.
1. In Subimage, open **Modules** > **GitHub**, and set the token snapshot location to the folder that holds the snapshot, such as the Cloud Run example's `snapshot_source` output. For S3, also enter the bucket's AWS account ID.

The collector can reach your server directly or through the same proxy that Subimage uses: `--server-url` accepts the GitHub module's `github_url` as is. Either way, the snapshot names your server's own web address, the one that `github_web_url` holds, so Subimage matches it to your organizations.

For details, see [Read classic personal access tokens](https://docs.subimage.io/docs/modules/github/setup#read-classic-personal-access-tokens) in the Subimage GitHub setup guide.

## Use with Cartography

Pass the bucket prefix or file to Cartography's `--github-enterprise-server-token-source`, in a run that also syncs the instance's organizations with `--github-config-env-var`. Cartography links each token to the organizations that its owner belongs to. See [Classic PATs on GitHub Enterprise Server](https://docs.cartography.dev/modules/github/config.html#classic-pats-on-github-enterprise-server).

## Development

```sh
uv sync --frozen --all-extras
make test
```

The Python distribution is `subimage-collector-github-enterprise-server`, and its module is `github_enterprise_server_collector`. Tests use synthetic API responses with a canary token, and they check that the canary never reaches the snapshot, a request URL, or an error.

The collector is licensed under [Apache 2.0](LICENSE).
