variable "name" {
  type    = string
  default = "ticketing"
}

variable "region" {
  type    = string
  default = "ap-south-1"
}

variable "instance_type" {
  type    = string
  default = "t3.small"
}

variable "db_instance_class" {
  type    = string
  default = "db.t4g.micro"
}

variable "key_name" {
  type        = string
  description = "Name of an existing EC2 key pair in the region."
}

variable "ssh_cidr" {
  type        = string
  description = "Your public IP as x.x.x.x/32."

  validation {
    condition     = var.ssh_cidr != "0.0.0.0/0"
    error_message = "Do not open SSH to the whole internet."
  }
}

variable "http_cidrs" {
  type        = list(string)
  description = "Who may reach the site on ports 80 and 443."
  default     = ["0.0.0.0/0"]
}

variable "deletion_protection" {
  type    = bool
  default = true
}

variable "budget_email" {
  type        = string
  description = "Gets an email at 80% of the monthly budget, and when the forecast passes 100%."

  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+$", var.budget_email))
    error_message = "budget_email must be an email address."
  }
}

variable "monthly_budget_usd" {
  type    = number
  default = 30
}

variable "managed_redis" {
  type        = bool
  description = "Use ElastiCache (Multi-AZ, TLS) instead of Redis on the API instance. Adds roughly the cost of two cache.t4g.micro nodes."
  default     = false
}

variable "redis_node_type" {
  type    = string
  default = "cache.t4g.micro"
}
