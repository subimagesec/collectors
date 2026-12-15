# Kubernetes CronJob

The manifest runs one collection a day at 02:00 UTC and writes a fixed S3 object. It creates a namespace, a service account, and a CronJob. It needs Kubernetes 1.27 or later for the `timeZone` field. Run it in a cluster that can reach the instance, which is often the simplest route to a private instance.

## Configure the manifest

To configure the manifest, follow these steps:

1. Replace the image with the collector image pinned by digest, for an architecture that matches the cluster's nodes.
1. Replace `https://github.example.com` with the URL that the cluster uses to reach the instance, and replace the S3 bucket, key, and region.
1. Provision a private bucket and a workload role outside this manifest. The role needs `s3:PutObject` on exactly `arn:aws:s3:::BUCKET/KEY`, where `BUCKET` and `KEY` come from the `--output` URL.
1. Set up workload identity for the service account. The example annotation uses [EKS IAM roles for service accounts](https://docs.aws.amazon.com/eks/latest/userguide/iam-roles-for-service-accounts.html): trust the subject `system:serviceaccount:subimage-collectors:ghes-token-collector`, and replace the role ARN. Don't add static access keys.
1. Deliver a Secret named `ghes-token-collector` with a `token` key to the namespace, through your secret-management process. The token is a site administrator's classic token with only the `site_admin` scope. Limit who can read Secrets or create workloads in this namespace.
1. If the instance uses a private certificate authority, mount a bundle that includes it and set `SSL_CERT_FILE` to its path.

To write to Cloud Storage on GKE instead, set `--output` to a `gs://` URL, remove the AWS variables and the EKS annotation, and grant the Kubernetes service account `roles/storage.objectUser` on the bucket through [Workload Identity Federation for GKE](https://cloud.google.com/kubernetes-engine/docs/how-to/workload-identity), with an IAM condition that limits it to the snapshot object: `resource.name == 'projects/_/buckets/BUCKET/objects/KEY'`.

## Apply and verify

1. Check and apply the manifest:

   ```sh
   kubectl apply --dry-run=server -f cronjob.yaml
   kubectl apply -f cronjob.yaml
   ```

1. Run one collection and follow its log:

   ```sh
   kubectl create job --from=cronjob/ghes-token-collector ghes-token-collector-manual -n subimage-collectors
   kubectl logs -f job/ghes-token-collector-manual -n subimage-collectors
   ```

1. Confirm that the object has a current `collected_at`.

The CronJob forbids overlapping scheduled runs, doesn't retry, and stops a run after 30 minutes. A failed run leaves the previous snapshot in place. This example grants no reader. A consumer, such as Subimage or Cartography, lists the snapshot's prefix before it reads the snapshot, so grant it both separately:

- **S3**: `s3:GetObject` on `arn:aws:s3:::BUCKET/KEY`, and `s3:ListBucket` on `arn:aws:s3:::BUCKET` with an `s3:prefix` condition that limits it to the snapshot's prefix. For Subimage, see [Read classic personal access tokens](https://docs.subimage.io/docs/modules/github/setup#read-classic-personal-access-tokens).
- **Cloud Storage**: `roles/storage.objectViewer` on a bucket that holds only snapshots. The role covers every object in the bucket, so don't grant it on a shared bucket.
