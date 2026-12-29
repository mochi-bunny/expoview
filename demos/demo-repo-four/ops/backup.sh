#!/usr/bin/env bash
# Copy the shop database and remove old copies.
set -euo pipefail

backup_database() {
  local database="$1" folder="$2"
  mkdir -p "$folder"
  sqlite3 "$database" ".backup '$folder/shop-$(date +%Y%m%d-%H%M%S).db'"
}

remove_old_backups() {
  local folder="$1"
  find "$folder" -name 'shop-*.db' -mtime +7 -delete
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  backup_database "${1:-shop.db}" "${2:-backups}"
  remove_old_backups "${2:-backups}"
fi
