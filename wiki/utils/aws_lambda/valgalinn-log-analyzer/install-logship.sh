#!/usr/bin/env bash
# install-logship.sh — install the systemd log shipper on an nginx host. Run as root.
set -Eeuo pipefail
[[ $EUID -eq 0 ]] || { echo "run as root" >&2; exit 1; }
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# dedicated unprivileged user, member of 'adm' so it can read /var/log/nginx
id -u logship &>/dev/null || useradd --system --no-create-home --shell /usr/sbin/nologin -G adm logship

install -m 0755 -o root -g root "$SRC/valgalinn-log-to-s3.sh"      /home/ec2-user/bin/valgalinn-log-to-s3.sh
install -m 0644 -o root -g root "$SRC/valgalinn-log-to-s3.service" /etc/systemd/system/
install -m 0644 -o root -g root "$SRC/valgalinn-log-to-s3.timer"   /etc/systemd/system/
[[ -f /etc/default/valgalinn-log-to-s3 ]] || \
  install -m 0644 -o root -g root "$SRC/valgalinn-log-to-s3.env" /etc/default/valgalinn-log-to-s3

# nginx log dir must be traversable+readable by group adm
chgrp -R adm /var/log/nginx || true
chmod 0750 /var/log/nginx   || true

systemctl daemon-reload
systemctl enable --now valgalinn-log-to-s3.timer

echo
echo "Edit /etc/default/valgalinn-log-to-s3, then verify:"
echo "  systemctl start valgalinn-log-to-s3.service   # one-shot test run"
echo "  journalctl -u valgalinn-log-to-s3.service -n 30 --no-pager"
echo "  systemctl list-timers valgalinn-log-to-s3.timer"
