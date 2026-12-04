#!/usr/bin/env sh
set -eu

PUID="${PUID:-0}"
PGID="${PGID:-0}"

mkdir -p "${XIAOWAN_CONFIG_DIR:-/config}" "${XIAOWAN_MEDIA_DIR:-/media}"

if [ "$PUID" != "0" ] || [ "$PGID" != "0" ]; then
  if ! getent group "$PGID" >/dev/null 2>&1; then
    groupadd -g "$PGID" xiaowan || true
  fi
  if ! id -u "$PUID" >/dev/null 2>&1; then
    useradd -u "$PUID" -g "$PGID" -M -s /bin/sh xiaowan || true
  fi
  chown -R "${PUID}:${PGID}" "${XIAOWAN_CONFIG_DIR:-/config}" || true
  exec gosu "${PUID}:${PGID}" "$@"
fi

exec "$@"
