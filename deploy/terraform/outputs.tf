output "domain_target_ip" {
  description = "DNS-A-Eintrag auf diese Adresse setzen"
  value       = hcloud_floating_ip.ingress.ip_address
}

output "app_ips" {
  value = hcloud_server.app[*].ipv4_address
}

output "db_ip" {
  value = one(hcloud_server.db[*].ipv4_address)
}

output "db_volume_device" {
  value = one(hcloud_volume.db[*].linux_device)
}
