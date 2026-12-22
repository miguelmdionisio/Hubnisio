#!/bin/sh
# Backups of the hub's database (M5 S4, README "Backups"): pg_dump, encrypted by restic before
# it leaves. The database connection comes from PG* variables, the repository from
# RESTIC_REPOSITORY, its password and the storage key from files in /run/secrets/backup.
set -eu
set -o pipefail

export RESTIC_PASSWORD_FILE="${RESTIC_PASSWORD_FILE:-/run/secrets/backup/restic-password}"
if [ -f /run/secrets/backup/s3-credentials ]; then
    export AWS_SHARED_CREDENTIALS_FILE=/run/secrets/backup/s3-credentials
fi

DUMP=hubnisio.dump
# How long backups are kept: 7 daily, 4 weekly, 12 monthly. "Within" a time, not a count, so
# someone who can add snapshots can't push the real ones out by adding more (restic's advice).
KEEP="--keep-within-daily 7d --keep-within-weekly 1m --keep-within-monthly 1y"

log() { echo "$(date -u '+%Y-%m-%dT%H:%M:%SZ') backup: $*"; }

sql() { psql --no-psqlrc --set ON_ERROR_STOP=1 -qAt "$@"; }

configured() {
    if [ -z "${RESTIC_REPOSITORY:-}" ]; then
        log "RESTIC_REPOSITORY is not set; nothing is backed up."
        return 1
    fi
    if [ ! -r "$RESTIC_PASSWORD_FILE" ]; then
        log "no readable password file at $RESTIC_PASSWORD_FILE; nothing is backed up."
        return 1
    fi
}

# One backup, recorded in core.backups only once restic has stored it. A failing pg_dump makes
# restic keep no snapshot. Each step returns on failure itself: `set -e` doesn't apply inside
# the `||` that loop() calls this from.
now() {
    configured || return 1
    restic backup --quiet --host hubnisio --stdin-filename "$DUMP" \
        --stdin-from-command -- pg_dump --format=custom --compress=0 || return 1
    snapshot=$(restic snapshots --host hubnisio --latest 1 --json |
        sed -n 's/.*"short_id":"\([0-9a-f]*\)".*/\1/p') || return 1
    [ -n "$snapshot" ] || return 1
    echo "INSERT INTO core.backups (snapshot_id) VALUES (:'id')" |
        sql --set "id=$snapshot" || return 1
    log "stored snapshot $snapshot."
}

# Nightly at 02:00 UTC, or at the next look if the machine was off.
due() {
    [ "$(sql -c "SELECT NOT EXISTS (SELECT FROM core.backups WHERE finished_at >=
        date_trunc('day', now() - interval '2 hours', 'UTC') + interval '2 hours')")" = t ]
}

loop() {
    trap 'exit 0' TERM INT
    while true; do
        if due; then
            # A failure is logged and tried again; after 48 hours the hub alerts.
            now || log "failed; trying again in an hour."
        fi
        sleep 3600 &
        wait $!
    done
}

# Rows per table, to compare a restore with its source.
counts() {
    sql --field-separator ' ' -c "
        SELECT table_schema || '.' || table_name,
               (xpath('/row/n/text()', query_to_xml(
                   format('SELECT count(*) AS n FROM %I.%I', table_schema, table_name),
                   false, true, '')))[1]::text
        FROM information_schema.tables
        WHERE table_type = 'BASE TABLE'
          AND table_schema IN ('core', 'finance', 'health', 'procrastinate', 'public')
        ORDER BY 1"
}

# Into an empty database, as its owner (PGUSER and PGPASSWORD given to `run`). Roles aren't in
# a dump: the groups it grants to are made here, the logins by the next `up`.
restore() {
    configured
    if [ "$(sql -c "SELECT count(*) FROM pg_namespace
            WHERE nspname IN ('core', 'finance', 'health', 'procrastinate')")" != 0 ]; then
        log "the database $PGDATABASE is not empty; restore only into a new one."
        exit 1
    fi
    for role in hub_ai hub_app hub_backup; do
        sql -c "DO \$\$ BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '$role') THEN
                CREATE ROLE $role NOLOGIN;
            END IF;
        END \$\$"
    done
    sql -c "GRANT pg_read_all_data TO hub_backup"
    restic dump --quiet --host hubnisio "${1:-latest}" "/$DUMP" |
        pg_restore --exit-on-error --single-transaction --no-owner --dbname "$PGDATABASE"
    log "restored ${1:-latest} into $PGDATABASE."
}

# From the PC, with a key that may delete: the server's can't.
prune() {
    configured
    # shellcheck disable=SC2086
    restic forget --host hubnisio --group-by host $KEEP --prune
}

command=${1:-loop}
[ $# -gt 0 ] && shift
case "$command" in
    loop | now | counts | prune) "$command" ;;
    restore) restore "$@" ;;
    init) configured && restic init ;;
    restic) configured && exec restic "$@" ;;
    *)
        echo "usage: backup [loop|now|init|counts|restore [snapshot]|prune|restic …]" >&2
        exit 2
        ;;
esac
