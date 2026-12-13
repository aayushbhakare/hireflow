#!/usr/bin/env sh
set -eu

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
REDIS_DIR="$ROOT_DIR/.redis"
mkdir -p "$REDIS_DIR"
chmod 700 "$REDIS_DIR"

exec redis-server "$ROOT_DIR/scripts/redis.conf" \
  --dir "$REDIS_DIR" \
  --logfile "$REDIS_DIR/redis.log" \
  --pidfile "$REDIS_DIR/redis.pid" \
  "$@"
