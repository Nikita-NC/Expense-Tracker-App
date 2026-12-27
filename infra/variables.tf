variable "my_ip" {
  type        = string
  description = "Your laptop's public IPv4 address, without /32"
}

variable "web_cidr" {
  type        = string
  default     = null
  description = "Who may open port 80. Default: only my_ip"
}

variable "db_user" {
  type    = string
  default = "admin"
}

variable "db_name" {
  type    = string
  default = "expensedb"
}

variable "db_password" {
  type      = string
  sensitive = true
  validation {
    condition     = can(regex("^[A-Za-z0-9]{12,41}$", var.db_password))
    error_message = "Use 12 to 41 letters and digits."
  }
}

variable "key_name" {
  type    = string
  default = "vockey"
}

variable "duckdns_domain" {
  type        = string
  default     = ""
  description = "Subdomain only, e.g. myexpense. Empty to skip"
}

variable "duckdns_token" {
  type      = string
  default   = ""
  sensitive = true
}

variable "app_timezone" {
  type    = string
  default = "Asia/Kathmandu"
}
