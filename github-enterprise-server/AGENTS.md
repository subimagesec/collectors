# GitHub Enterprise Server collector: agent guide

The collector exports metadata about every classic personal access token on a
GitHub Enterprise Server instance: owner, scopes, note, creation time, and
expiration. It never exports a token value or a token hash. It runs once, writes
one JSON snapshot to a local file, S3, or Google Cloud Storage, and exits.

GitHub Enterprise Server lists classic tokens only through `GET /admin/tokens`,
which needs a site administrator's classic token with the `site_admin` scope.
GitHub Apps can't call it. That is why this collector exists: the customer keeps
the site administrator token, and only the metadata leaves their network.

Two consumers read the snapshot:

- **Cartography**: `cartography --selected-modules github,ontology --github-config-env-var GITHUB_CONFIG --github-enterprise-server-token-source <file, directory, or bucket prefix>`.
  See [Classic PATs on GitHub Enterprise Server](https://docs.cartography.dev/modules/github/config.html#classic-pats-on-github-enterprise-server).
- **Subimage**: the GitHub module in Subimage, a managed Cartography that is
  faster to run and operate. See the
  [Subimage setup guide](https://docs.subimage.io/docs/modules/github/setup#read-classic-personal-access-tokens)
  or [subimage.io](https://subimage.io).

## Set up the collector for a user

Ask the user which consumer they use (Cartography or Subimage), which cloud
holds the bucket, and how the job reaches the instance. Then follow these steps
in order:

1. **Create the token.** A site administrator creates a classic personal access
   token with only the `site_admin` scope, ideally on a dedicated service user.
   Tell the user plainly that this scope is full administrative access to the
   instance, and that the token must stay in their secret manager.

2. **Store the token.** Never print it or write it to a file. Pipe it into the
   secret store of the cloud that runs the collector. On Google Cloud:

   ```sh
   gcloud secrets create ghes-collector-token --data-file=-
   ```

   Pass the secret and its version (`1`) to the Cloud Run example as
   `token_secret_id` and `token_secret_version`.

3. **Check reachability.** The job needs HTTPS to the instance, often a private
   address. If the instance sits behind a proxy, use the proxy's URL as
   `--server-url`. If the instance uses a private certificate authority, mount a
   bundle and set `SSL_CERT_FILE`.

4. **Deploy a scheduled example.**

   | Cloud | Example | Reader access |
   | --- | --- | --- |
   | Google Cloud | [Cloud Run and Cloud Scheduler](examples/cloud-run/README.md) | Add the reader's full IAM principal to `snapshot_readers`: for Subimage, the principal its GitHub module settings show, such as `serviceAccount:si-INSTALL_ID-github@PROJECT_ID.iam.gserviceaccount.com` when Subimage runs on GKE in the user's project. |
   | Kubernetes | [CronJob](examples/kubernetes/README.md) | Grant list and read access to the snapshot's prefix yourself. For Subimage on S3, create `SubImageGitHubTokenSnapshotRole` from the Subimage setup guide. |

   Pin `ghcr.io/subimagesec/collectors/github-enterprise-server` by digest:

   ```sh
   docker buildx imagetools inspect ghcr.io/subimagesec/collectors/github-enterprise-server:<version>
   ```

5. **Run it once by hand** and confirm that a snapshot appears at the output
   key. Don't wait for the schedule.

6. **Connect the consumer.**
   - Subimage: in **Modules** > **GitHub**, set the token snapshot location to
     the Cloud Run example's `snapshot_source` output, or to the
     `s3://<bucket>/<prefix>/` that the CronJob writes to plus the bucket's AWS
     account ID. The GitHub module must already sync the instance's
     organizations. Then run a sync.
   - Cartography: pass the bucket prefix to
     `--github-enterprise-server-token-source` in the same run that syncs the
     instance's organizations, because a token connects to the organizations
     that its owner belongs to.

## Gotchas

- **Use one collector per instance and one fixed output key.** Consumers read
  every `.json` object under the prefix and keep the newest snapshot for each
  `server_url`. Old timestamped copies are re-read on every sync.
- **`server_url` comes from the token owner's profile URL**, not from
  `--server-url`. That keeps graph IDs on the instance's own host when the
  collector reaches it through a proxy.
- **Errors are deliberately generic** so they never echo API responses. To
  debug, call `GET /api/v3/user` with the same token from the same network and
  check the `X-OAuth-Scopes` header.
- Notes are free text that users write. Pass `--omit-notes` (or set
  `include_notes = false` in an example) if the user wants them left out.

## Code map

| Path | Purpose |
| --- | --- |
| `src/github_enterprise_server_collector/github.py` | API client, validation, and snapshot assembly. |
| `src/github_enterprise_server_collector/output.py` | Atomic publication to a file, S3, or GCS. |
| `schemas/v1.json`, `docs/format.md` | The snapshot contract that Cartography and Subimage depend on. |
| `examples/` | Terraform and Kubernetes deployments. CI validates them. |

## Change the collector

- Run `make test`. Tests use a fake API with a canary token. A new field needs a
  test that proves the canary never reaches the snapshot, a URL, or an error.
- A snapshot format change updates `schemas/v1.json` and `docs/format.md`, and
  needs a matching change in Cartography's
  `cartography/intel/github/personal_access_token_snapshots.py`.
- Bump `version` in `pyproject.toml` for a release, then a maintainer tags
  `github-enterprise-server/v<version>` on `main`.
