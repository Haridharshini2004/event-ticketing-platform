output "api_public_ip" {
  value = aws_instance.api.public_ip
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
