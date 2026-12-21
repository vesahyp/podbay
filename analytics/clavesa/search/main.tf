# clavesa pipeline
terraform {
  required_providers {
    aws = { source = "hashicorp/aws", version = "= 6.73.0" }
  }
}

data "terraform_remote_state" "workspace" {
  backend = "local"
  config  = { path = "${path.module}/../terraform.tfstate" }
}
module "search_console" {
  source        = "../.clavesa/modules/v2.34.5/transform/aws"
  name          = "search_console"
  pipeline_name = var.pipeline_name

  bucket = data.terraform_remote_state.workspace.outputs.pipeline_bucket

  catalog = "clavesa_podbay_traffic"
  schema  = var.schema

  system_catalog     = "clavesa_podbay_traffic_system"
  language           = "sql"
  output_definitions = { default = { mode = "replace" } }


  sql    = "SELECT * FROM gsc WHERE grain IN ('page', 'query') AND parse_url(page, 'HOST') IN ('podbay.tienoo.com', 'app.podbay.tienoo.com')"
  inputs = { gsc = "sources.search" }

}

