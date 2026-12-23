#!/bin/sh
# Sets up a fresh Ubuntu 24.04 server: Postgres, the scrapers, timed runs and nightly backups.
# Run as root from a clone in /opt/bikescraper. Safe to run again after `git pull`.
set -eu
export DEBIAN_FRONTEND=noninteractive
app=$(cd "$(dirname "$0")/.." && pwd)

apt-get update -q
apt-get install -yq postgresql python3-venv

# The scrapers run as their own user, which Postgres recognises without a password.
id bikes >/dev/null 2>&1 || useradd --system --home-dir /var/lib/bikes --create-home bikes
db() { (cd / && runuser -u postgres -- "$@"); }
db psql -qtc "select 1 from pg_roles where rolname = 'bikes'" | grep -q 1 || db createuser bikes
db psql -qtc "select 1 from pg_database where datname = 'bikes'" | grep -q 1 || db createdb -O bikes bikes
install -d -o bikes -g bikes -m 700 /var/backups/bikes

python3 -m venv "$app/.venv"
"$app/.venv/bin/pip" install -q -e "$app[postgres]"

cat > /usr/local/bin/bikescraper <<END
#!/bin/sh
cd / && exec runuser -u bikes -- env DATABASE_URL=postgresql:///bikes "$app/.venv/bin/bikescraper" "\$@"
END
chmod 755 /usr/local/bin/bikescraper

for unit in bikescraper bikes-backup; do
    sed "s|@APP@|$app|g" "$app/deploy/$unit.service" > "/etc/systemd/system/$unit.service"
    cp "$app/deploy/$unit.timer" /etc/systemd/system/
done
systemctl daemon-reload
systemctl enable --now bikescraper.timer bikes-backup.timer
