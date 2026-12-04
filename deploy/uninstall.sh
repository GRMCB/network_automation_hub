#!/usr/bin/env bash
# Remove the confgen service and code. Keeps /etc/confgen and /var/lib/confgen (your SoT and
# builds) unless you pass --purge.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "run as root: sudo $0" >&2; exit 1; }

systemctl disable --now confgen 2>/dev/null || true
rm -f /etc/systemd/system/confgen.service /usr/local/bin/confgen /usr/local/bin/confgen-workflows
systemctl daemon-reload
rm -rf /opt/confgen

if [[ ${1:-} == --purge ]]; then
  rm -rf /etc/confgen /var/lib/confgen
  userdel confgen 2>/dev/null || true
  echo "removed confgen, its config, data and user"
else
  echo "removed confgen; kept /etc/confgen and /var/lib/confgen (use --purge to delete them)"
fi
