variable "project_id" {
  type        = string
  description = "Existing Google Cloud project in which to create the collector resources."
}

variable "region" {
  type        = string
  description = "Region for the Cloud Run job, scheduler, and snapshot bucket."
  default     = "us-central1"
}

variable "name" {
  type        = string
  description = "Resource name prefix; limited to fit service account ID limits."
  default     = "ghes-token-collector"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,22}[a-z0-9]$", var.name))
    error_message = "Use 3 to 24 lowercase letters, digits, or hyphens, starting with a letter and ending with a letter or digit."
  }
}

variable "server_url" {
  type        = string
  description = "https:// URL of the GitHub Enterprise Server instance, or of a proxy in front of its API."

  validation {
    condition     = can(regex("^https://[^/?#@]+(/[^?#]*)?$", var.server_url))
    error_message = "Provide an https:// URL without credentials, a query, or a fragment."
  }
}

variable "vpc_subnetwork" {
  type        = string
  description = "Subnetwork for Direct VPC egress, as a name or self link, when the instance has a private address. Leave null for an instance that the internet can reach."
  default     = null
}

variable "collector_image" {
  type        = string
  description = "Collector image available to Cloud Run, pinned to an immutable sha256 digest."

  validation {
    condition     = can(regex("^.+@sha256:[0-9a-f]{64}$", var.collector_image))
    error_message = "Provide a full image reference ending in @sha256:<64 lowercase hex characters>."
  }
}

variable "token_secret_id" {
  type        = string
  description = "ID of an existing Secret Manager secret in this project; payload is never read by Terraform."
}

variable "token_secret_version" {
  type        = string
  description = "Existing numeric secret version containing the site administrator token with only the site_admin scope."

  validation {
    condition     = can(regex("^[1-9][0-9]*$", var.token_secret_version))
    error_message = "Pin a numeric secret version; do not use latest."
  }
}

variable "bucket_name" {
  type        = string
  description = "Globally unique name for a new private snapshot bucket."

  validation {
    condition = (
      length(var.bucket_name) >= 3 &&
      length(var.bucket_name) <= 222 &&
      can(regex("^[a-z0-9][a-z0-9._-]*[a-z0-9]$", var.bucket_name)) &&
      !can(cidrhost("${var.bucket_name}/32", 0)) &&
      alltrue([for component in split(".", var.bucket_name) : length(component) <= 63])
    )
    error_message = "Use 3 to 63 lowercase letters, digits, hyphens, underscores, or dots, starting and ending with a letter or digit. Dotted names may have up to 222 characters, with each component at most 63 characters. IPv4 addresses are not allowed."
  }
}

variable "output_object" {
  type        = string
  description = "Object key replaced after each successful collection."
  default     = "github-enterprise-server/snapshot.json"

  validation {
    condition     = can(regex("^[A-Za-z0-9][A-Za-z0-9/_.-]*\\.json$", var.output_object))
    error_message = "Use a relative object key that ends in .json and contains letters, digits, slashes, underscores, dots, or hyphens."
  }
}

variable "schedule" {
  type        = string
  description = "Cloud Scheduler unix-cron or groc schedule, evaluated in UTC."
  default     = "0 2 * * *"
}

variable "snapshot_readers" {
  type        = list(string)
  description = "IAM members, such as a consumer's service account or workload identity principal, granted read access to the snapshot bucket."
  default     = []
}

variable "include_notes" {
  type        = bool
  description = "Include token notes. Set to false to leave out notes, which are free text that users write."
  default     = true
}
