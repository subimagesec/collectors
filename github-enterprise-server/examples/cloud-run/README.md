# Scheduled collector on Cloud Run

This Terraform root creates a Cloud Run job, a daily Cloud Scheduler trigger, a private Cloud Storage bucket, and separate runtime and scheduler service accounts. It references an existing Secret Manager secret version, and it never creates or reads the token.

## Before you begin

You need the following:

- Terraform 1.5 or later, and Google Cloud application default credentials that can enable the listed APIs, create the resources and service accounts, and grant their IAM roles.
- `iam.serviceAccounts.actAs` on the two service accounts that this example creates, `NAME-run` and `NAME-cron`. The `roles/iam.serviceAccountUser` role includes it.
- A Secret Manager secret in the project whose numeric version holds a site administrator's classic token with only the `site_admin` scope. See [Create the token](../../README.md#create-the-token).
- The collector image in a registry that Cloud Run can pull from, pinned by digest.
- A route from the region to the instance. If the instance has a private address, set `vpc_subnetwork` to a subnetwork that reaches it. The job then uses [Direct VPC egress](https://cloud.google.com/run/docs/configuring/vpc-direct-vpc) for private ranges and reaches Cloud Storage directly.

## Deploy

To deploy the collector, follow these steps:

1. Copy the example variables:

   ```sh
   cp terraform.tfvars.example terraform.tfvars
   ```

1. In `terraform.tfvars`, replace the project, image digest, `server_url`, secret, and bucket name. Don't put a token value in this file.
1. Apply the configuration:

   ```sh
   terraform init
   terraform plan -out=collector.tfplan
   terraform apply collector.tfplan
   ```

Cloud Run injects the secret version into `GHES_SITE_ADMIN_TOKEN` at runtime. After you rotate the token, add a secret version, update `token_secret_version`, and apply again.

The runtime identity can read only the configured secret and replace only the configured snapshot object. The scheduler identity can only start this job.

## Run and verify

To run the job once and wait for it, use the `job_name` output:

```sh
gcloud run jobs execute JOB_NAME --project PROJECT_ID --region REGION --wait
```

Replace `JOB_NAME`, `PROJECT_ID`, and `REGION` with your values. Then confirm that the object at the `output_uri` output has a current `collected_at`.

The default schedule is daily at 02:00 UTC, with a 30-minute timeout and no retries. Monitor failed executions and the snapshot's age: a successful scheduler request starts the job but doesn't prove that the collection succeeded.

## Grant a consumer read access

Add each consumer's principal to `snapshot_readers`, which grants `roles/storage.objectViewer` on the bucket. Then give the consumer the `snapshot_source` output:

- **Subimage**: add the principal that Subimage reads as: the **GCP** module's service account (`serviceAccount:SERVICE_ACCOUNT_EMAIL`) or Workload Identity Federation principal (`principalSet://...`). When Subimage runs on GKE in your own project and the **GCP** module holds no key or Workload Identity Federation settings, add `serviceAccount:si-INSTALL_ID-github@PROJECT_ID.iam.gserviceaccount.com`, which the GitHub module settings show. Then enter `snapshot_source` as the token snapshot location in **Modules** > **GitHub**. See the [Subimage setup guide](https://docs.subimage.io/docs/modules/github/setup#read-classic-personal-access-tokens).
- **Cartography**: pass `snapshot_source` to `--github-enterprise-server-token-source`.
