# UNVALIDATED TEMPLATE: Azure resource write/delete events -> Event Grid system topic -> Event Hub
variable "subscription_id" {}
variable "rg" {}
variable "location" { default = "eastus" }
resource "azurerm_eventhub_namespace" "ns" { name = "cmdb-ns" location = var.location resource_group_name = var.rg sku = "Standard" }
resource "azurerm_eventhub" "hub" { name = "cmdb-events" namespace_name = azurerm_eventhub_namespace.ns.name resource_group_name = var.rg partition_count = 4 message_retention = 3 }
resource "azurerm_eventgrid_system_topic" "sub" {
  name = "cmdb-sub-topic" resource_group_name = var.rg location = "Global"
  source_arm_resource_id = "/subscriptions/${var.subscription_id}" topic_type = "Microsoft.Resources.Subscriptions"
}
resource "azurerm_eventgrid_system_topic_event_subscription" "to_hub" {
  name = "cmdb-to-hub" system_topic = azurerm_eventgrid_system_topic.sub.name resource_group_name = var.rg
  included_event_types = ["Microsoft.Resources.ResourceWriteSuccess", "Microsoft.Resources.ResourceDeleteSuccess"]
  eventhub_endpoint_id = azurerm_eventhub.hub.id
}
