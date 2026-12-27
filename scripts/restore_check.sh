#!/bin/sh
# Restore to a new database without overwriting existing data.
set -eu
umask 077
backup="${1:-../zrds.dump}"
test ! -e "$backup" || { echo "Choose a new backup name"; exit 1; }
restore="zrds_check_$(date +%Y%m%d%H%M%S)"
pg() { docker compose exec -T db "$@"; }
pg pg_dump -Fc -U zrds zrds > "$backup"
pg createdb -U zrds "$restore"
pg pg_restore --exit-on-error --no-owner -U zrds --dbname="$restore" < "$backup"
for table in message message_version locator folder run source_part fragment model_call event evidence snapshot delivery correction access_log vault.blob; do
  query="select count(*),coalesce(sum(hashtextextended(row_to_json(t)::text,0)),0) from $table t"
  original=$(pg psql -At -U zrds -d zrds -c "$query")
  restored=$(pg psql -At -U zrds -d "$restore" -c "$query")
  test "$original" = "$restored" || { echo "Mismatch: $table";exit 1; }
  echo "$table $(echo "$original" | cut -d'|' -f1) OK"
done
echo "$restore verified"
