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
  description = "Who may reach the API over plain HTTP."
  default     = ["0.0.0.0/0"]
}

variable "deletion_protection" {
  type    = bool
  default = true
}
