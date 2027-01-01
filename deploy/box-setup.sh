#!/usr/bin/env bash
#
# Chronos - server preparation, ONCE, as root (safe to re-run).
# The site has its own Unix user, without sudo (OPERATIONS.md §3.31):
#   /srv/chronos/Chronos  code and venv, chronos:chronos 750 - unreadable for the other sites
# nginx (www-data) only reads the other folders below.
set -euo pipefail
umask 027
ROOT=/srv/chronos
APP=$ROOT/Chronos
id chronos >/dev/null 2>&1 || useradd --system --user-group --home-dir "$ROOT/home" --no-create-home --shell /usr/sbin/nologin chronos
install -d -m 755 -o root -g root "$ROOT"
install -d -m 750 -o chronos -g chronos "$APP"
# pwsh (Exchange aliases) writes its caches in $HOME.
install -d -m 700 -o chronos -g chronos "$ROOT/home"
install -d -m 2750 -o chronos -g www-data "$ROOT/static"
install -d -m 2750 -o chronos -g www-data "$ROOT/media"
[ -d "$APP/.git" ] || sudo -u chronos bash -c "umask 027; git clone --quiet https://github.com/Foxugly/Chronos.git $APP"
if [ ! -x "$APP/.venv/bin/python" ]; then
  sudo -u chronos bash -c "umask 027; cd $APP && /usr/bin/python3.14 -m venv .venv \
    && .venv/bin/pip install --quiet --no-cache-dir --require-hashes --no-deps -r requirements.txt && .venv/bin/pip check"
fi
echo "[box-setup] $(id chronos) ; $ROOT ready"
