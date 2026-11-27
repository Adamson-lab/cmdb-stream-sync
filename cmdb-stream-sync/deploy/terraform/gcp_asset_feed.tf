# UNVALIDATED TEMPLATE: Cloud Asset Inventory feed -> Pub/Sub (org-level feed recommended in production)
variable "project" {}
resource "google_pubsub_topic" "assets" { name = "cmdb-asset-changes" project = var.project }
resource "google_pubsub_subscription" "pipeline" {
  name = "cmdb-pipeline" topic = google_pubsub_topic.assets.name project = var.project
  ack_deadline_seconds = 60
  dead_letter_policy { dead_letter_topic = google_pubsub_topic.dlq.id max_delivery_attempts = 5 }
}
resource "google_pubsub_topic" "dlq" { name = "cmdb-asset-dlq" project = var.project }
resource "google_cloud_asset_project_feed" "feed" {
  project = var.project feed_id = "cmdb-feed" content_type = "RESOURCE"
  asset_types = ["compute.googleapis.com/Instance", "storage.googleapis.com/Bucket", "sqladmin.googleapis.com/Instance",
                 "container.googleapis.com/Cluster", "compute.googleapis.com/ForwardingRule"]
  feed_output_config { pubsub_destination { topic = google_pubsub_topic.assets.id } }
}
