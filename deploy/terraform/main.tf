# CoFon bei Hetzner Cloud: 2 App-Server (aktiv/Standby), 1 DB-Server, privates Netz.
terraform {
  required_version = ">= 1.6"
  required_providers {
    hcloud = {
      source  = "hetznercloud/hcloud"
      version = "~> 1.48"
    }
  }
}

# Token über die Umgebungsvariable HCLOUD_TOKEN, nie in Dateien.
provider "hcloud" {}

resource "hcloud_ssh_key" "admin" {
  name       = "cofon-admin"
  public_key = var.ssh_public_key
}

resource "hcloud_network" "private" {
  name     = "cofon"
  ip_range = "10.0.0.0/16"
}

resource "hcloud_network_subnet" "private" {
  network_id   = hcloud_network.private.id
  type         = "cloud"
  network_zone = "eu-central"
  ip_range     = "10.0.1.0/24"
}

resource "hcloud_firewall" "app" {
  name = "cofon-app"

  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "22"
    source_ips = var.admin_ips
  }
  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "80"
    source_ips = ["0.0.0.0/0", "::/0"]
  }
  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "443"
    source_ips = ["0.0.0.0/0", "::/0"]
  }
  # Sprachpakete (SRTP, nur verschlüsselt akzeptiert).
  rule {
    direction  = "in"
    protocol   = "udp"
    port       = "10000-20000"
    source_ips = var.rtp_source_ips
  }
}

resource "hcloud_firewall" "db" {
  name = "cofon-db"

  # Postgres ist nur über das private Netz erreichbar (Firewall gilt nur öffentlich).
  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "22"
    source_ips = var.admin_ips
  }
}

resource "hcloud_placement_group" "spread" {
  name = "cofon-spread"
  type = "spread"
}

resource "hcloud_server" "app" {
  count              = var.app_count
  name               = "cofon-app-${count.index + 1}"
  server_type        = var.app_server_type
  image              = "ubuntu-24.04"
  location           = var.location
  ssh_keys           = [hcloud_ssh_key.admin.id]
  firewall_ids       = [hcloud_firewall.app.id]
  placement_group_id = hcloud_placement_group.spread.id
  user_data          = templatefile("${path.module}/cloud-init.yaml", { floating_ip = hcloud_floating_ip.ingress.ip_address })

  network {
    network_id = hcloud_network.private.id
    ip         = "10.0.1.${11 + count.index}"
  }

  depends_on = [hcloud_network_subnet.private]

  lifecycle {
    ignore_changes = [user_data]
  }
}

resource "hcloud_server" "db" {
  count        = var.separate_db ? 1 : 0
  name         = "cofon-db"
  server_type  = var.db_server_type
  image        = "ubuntu-24.04"
  location     = var.location
  ssh_keys     = [hcloud_ssh_key.admin.id]
  firewall_ids = [hcloud_firewall.db.id]
  user_data    = templatefile("${path.module}/cloud-init.yaml", { floating_ip = "" })
  backups      = false # Backups laufen verschlüsselt über deploy/scripts/backup.sh

  network {
    network_id = hcloud_network.private.id
    ip         = "10.0.1.10"
  }

  depends_on = [hcloud_network_subnet.private]

  lifecycle {
    ignore_changes  = [user_data]
    prevent_destroy = true
  }
}

resource "hcloud_volume" "db" {
  count    = var.separate_db ? 1 : 0
  name     = "cofon-db-data"
  size     = var.db_volume_gb
  location = var.location

  lifecycle {
    prevent_destroy = true
  }
}

resource "hcloud_volume_attachment" "db" {
  count     = var.separate_db ? 1 : 0
  volume_id = hcloud_volume.db[0].id
  server_id = hcloud_server.db[0].id
}

# Diese Adresse bekommt die Domain; beim Ausfall wird sie auf den Standby umgehängt.
resource "hcloud_floating_ip" "ingress" {
  name          = "cofon-ingress"
  type          = "ipv4"
  home_location = var.location
}

resource "hcloud_floating_ip_assignment" "ingress" {
  floating_ip_id = hcloud_floating_ip.ingress.id
  server_id      = hcloud_server.app[0].id

  lifecycle {
    ignore_changes = [server_id] # Failover nicht durch Terraform zurückdrehen
  }
}
