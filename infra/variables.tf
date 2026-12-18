variable "region" {
  type    = string
  default = "eu-north-1"
}

variable "availability_zone" {
  type    = string
  default = "eu-north-1a"
}

variable "my_ip" {
  type = string
}

variable "key_name" {
  type = string
}

variable "tavily_api_key" {
  type      = string
  sensitive = true
}