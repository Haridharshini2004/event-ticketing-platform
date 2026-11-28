output "api_public_ip" {
  description = "Elastic IP: point your domain's A record here."
  value       = aws_eip.api.public_ip
}

output "db_host" {
  value = aws_db_instance.db.address
}

output "db_password" {
  value     = random_password.db.result
  sensitive = true
}

output "image_bucket" {
  value = aws_s3_bucket.images.bucket
}

# rediss:// needs ssl_cert_reqs spelled out for Celery.
output "redis_url" {
  value     = var.managed_redis ? "${local.redis_base_url}/0?ssl_cert_reqs=required" : null
  sensitive = true
}

output "celery_broker_url" {
  value     = var.managed_redis ? "${local.redis_base_url}/1?ssl_cert_reqs=required" : null
  sensitive = true
}

output "celery_result_backend" {
  value     = var.managed_redis ? "${local.redis_base_url}/2?ssl_cert_reqs=required" : null
  sensitive = true
}
