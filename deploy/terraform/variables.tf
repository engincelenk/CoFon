variable "ssh_public_key" {
  type        = string
  description = "Dein öffentlicher SSH-Schlüssel"
}

variable "admin_ips" {
  type        = list(string)
  description = "IP-Bereiche, die per SSH zugreifen dürfen, z. B. [\"203.0.113.7/32\"]"

  validation {
    condition     = length(var.admin_ips) > 0 && !contains(var.admin_ips, "0.0.0.0/0")
    error_message = "SSH nie für alle öffnen."
  }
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

# Testbetrieb: ein Server mit allem. Produktion: app_count = 2 und separate_db = true.
variable "app_count" {
  type    = number
  default = 1

  validation {
    condition     = contains([1, 2], var.app_count)
    error_message = "1 oder 2 App-Server."
  }
}

variable "separate_db" {
  type    = bool
  default = false
}
