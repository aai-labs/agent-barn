#!/bin/sh
# Writes PgBouncer's configuration from the environment and starts it. The Helm chart
# and the Compose `pgbouncer` service both run this file, so a cluster and a developer's
# machine pool connections the same way (docs/architecture/connection-pooling.md).
#
#   PGBOUNCER_SERVER_HOST, PGBOUNCER_SERVER_PORT   the PostgreSQL server (port: 5432)
#   PGBOUNCER_USER, PGBOUNCER_PASSWORD             the one role clients sign in as
#   PGBOUNCER_DATABASES                            one "name pool_size reserve_pool_size" per line
#   PGBOUNCER_MAX_CLIENT_CONN                      client connections accepted (1000)
set -eu

: "${PGBOUNCER_SERVER_HOST:?PGBOUNCER_SERVER_HOST is required}"
: "${PGBOUNCER_USER:?PGBOUNCER_USER is required}"
: "${PGBOUNCER_PASSWORD:?PGBOUNCER_PASSWORD is required}"
: "${PGBOUNCER_DATABASES:?PGBOUNCER_DATABASES is required}"

directory="${PGBOUNCER_CONFIG_DIR:-/tmp/pgbouncer}"
mkdir -p "$directory"
umask 077

# A double quote inside a quoted value is written twice.
quoted() { printf '%s' "$1" | sed 's/"/""/g'; }
printf '"%s" "%s"\n' "$(quoted "$PGBOUNCER_USER")" "$(quoted "$PGBOUNCER_PASSWORD")" > "$directory/userlist.txt"

{
  echo "[databases]"
  # Each database's server connections are capped at its pool plus its reserve, whatever
  # number of users connect, so the sum over databases is what PostgreSQL has to allow.
  echo "$PGBOUNCER_DATABASES" | while read -r name pool reserve; do
    [ -n "$name" ] || continue
    : "${pool:?pool_size is required for database $name}"
    echo "$name = host=$PGBOUNCER_SERVER_HOST port=${PGBOUNCER_SERVER_PORT:-5432}" \
      "pool_size=$pool reserve_pool_size=${reserve:-0} max_db_connections=$((pool + ${reserve:-0}))"
  done
  cat <<INI
[pgbouncer]
listen_addr = 0.0.0.0
listen_port = 5432
unix_socket_dir =
auth_type = scram-sha-256
auth_file = $directory/userlist.txt
; A role that is not in that file (a workload with a role and database of its own on this
; server, such as the job engine) is checked against the password PostgreSQL holds for
; it, which PgBouncer reads as the role above. Such a role needs no entry here and its
; password can change without a restart.
auth_user = $PGBOUNCER_USER
; A server connection goes back to its pool at the end of every transaction. Nothing
; that connects here may depend on a session: no session-level advisory locks, LISTEN,
; session SET, WITH HOLD cursors or temporary tables that outlive a transaction.
pool_mode = transaction
max_client_conn = ${PGBOUNCER_MAX_CLIENT_CONN:-1000}
; The job engine sets these when it connects; without this entry PgBouncer refuses the
; connection, and with it each client's value follows it to whichever server it is given.
track_extra_parameters = statement_timeout, idle_in_transaction_session_timeout
ignore_startup_parameters = extra_float_digits
; SHOW POOLS and the other read-only console commands, as the application's role.
stats_users = $PGBOUNCER_USER
INI
} > "$directory/pgbouncer.ini"

exec pgbouncer "$directory/pgbouncer.ini"
