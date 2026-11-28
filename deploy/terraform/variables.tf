variable "ssh_public_key" {
  type        = string
  description = "Dein öffentlicher SSH-Schlüssel"
}

variable "admin_ips" {
  type        = list(string)
  description = "IP-Bereiche, die per SSH zugreifen dürfen, z. B. [\"203.0.113.7/32\"]"
}

variable "location" {
  type    = string
  default = "nbg1" # Nürnberg

  validation {
    condition     = contains(["nbg1", "fsn1", "hel1"], var.location)
    error_message = "Nur EU-Standorte sind erlaubt."
  }
}

variable "app_server_type" {
  type    = string
  default = "ccx23" # dedizierte vCPU, wegen Spracherkennung
}

variable "db_server_type" {
  type    = string
  default = "cx22"
}

variable "db_volume_gb" {
  type    = number
  default = 20
}

variable "rtp_source_ips" {
  type    = list(string)
  default = ["0.0.0.0/0", "::/0"]
}
