output "job_name" {
  description = "Cloud Run job name for execution and monitoring."
  value       = google_cloud_run_v2_job.collector.name
}

output "output_uri" {
  description = "Destination of successful snapshots."
  value       = "gs://${google_storage_bucket.snapshots.name}/${var.output_object}"
}

output "runtime_service_account" {
  description = "Identity used to read the token and write the snapshot."
  value       = google_service_account.runtime.email
}

output "snapshot_source" {
  description = "Snapshot prefix for Subimage's GitHub module token snapshot location or Cartography's --github-enterprise-server-token-source. Add the reader's principal to snapshot_readers, which grants read access to the whole snapshot bucket."
  value       = "gs://${google_storage_bucket.snapshots.name}/${dirname(var.output_object) == "." ? "" : "${dirname(var.output_object)}/"}"
}
