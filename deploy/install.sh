#!/usr/bin/env bash
# Install or upgrade confgen on a systemd Linux host. Run as root from a checkout:
#   sudo ./deploy/install.sh
# Re-running upgrades the code and keeps your config, token, SoT and builds.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PREFIX=/opt/confgen
ETC=/etc/confgen
DATA=/var/lib/confgen
PY="${PYTHON:-python3}"

[[ $EUID -eq 0 ]] || { echo "run as root: sudo $0" >&2; exit 1; }
command -v systemctl >/dev/null || { echo "systemd is required" >&2; exit 1; }
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
  || { echo "Python 3.11+ is required (set PYTHON=/path/to/python3.x)" >&2; exit 1; }
"$PY" -c 'import venv, ensurepip' 2>/dev/null \
  || { echo "Python venv support is missing (Debian/Ubuntu: apt install python3-venv)" >&2; exit 1; }

echo "== service user and folders"
id confgen &>/dev/null || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin confgen
install -d -o confgen -g confgen -m 2775 "$DATA"
install -d -m 755 "$PREFIX" "$ETC"

echo "== application in $PREFIX/venv"
[[ -x $PREFIX/venv/bin/python ]] || "$PY" -m venv "$PREFIX/venv"
"$PREFIX/venv/bin/pip" install --quiet --upgrade pip
"$PREFIX/venv/bin/pip" install --quiet --upgrade "$SRC"
install -m 644 "$SRC/README.md" "$PREFIX/README.md"
ln -sf "$PREFIX/venv/bin/confgen" /usr/local/bin/confgen
ln -sf "$PREFIX/venv/bin/confgen-workflows" /usr/local/bin/confgen-workflows

echo "== configuration in $ETC (existing files are kept)"
[[ -f $ETC/confgen.toml ]] || install -m 644 "$SRC/deploy/confgen.toml" "$ETC/confgen.toml"
if [[ ! -f $ETC/confgen.env ]]; then
  token="$("$PY" -c 'import secrets; print(secrets.token_hex(24))')"
  ( umask 027; printf 'CONFGEN_API_TOKEN=%s\n' "$token" > "$ETC/confgen.env" )
  chgrp confgen "$ETC/confgen.env"
  echo "   generated an API token in $ETC/confgen.env"
fi

echo "== data in $DATA (existing SoT is kept)"
for d in sot sim; do
  [[ -e $DATA/$d ]] || cp -r "$SRC/$d" "$DATA/$d"
done
chown -R confgen:confgen "$DATA"
chmod -R g+rwX "$DATA"
find "$DATA" -type d -exec chmod g+s {} +

echo "== systemd unit"
install -m 644 "$SRC/deploy/confgen.service" /etc/systemd/system/confgen.service
systemctl daemon-reload
systemctl enable --now confgen
systemctl restart confgen

echo
echo "confgen is installed. Next:"
echo "  sudo usermod -aG confgen \$USER     # then log in again, to run 'confgen build' etc."
echo "  systemctl status confgen"
echo "  confgen status"
echo "  curl -H \"Authorization: Bearer \$(sudo sed -n 's/^CONFGEN_API_TOKEN=//p' $ETC/confgen.env)\" http://127.0.0.1:8080/devices"
