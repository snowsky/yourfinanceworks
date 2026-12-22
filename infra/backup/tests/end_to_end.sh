#!/usr/bin/env bash
# Back up one postgres and a fake checkout, verify, restore into an empty postgres.
# Needs only Docker. Creates and removes its own containers, network and temp folder.
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
id="yfwbk-$$"
work=$(mktemp -d)
image="$id-image"
cleanup() {
  docker rm -f "$id-src" "$id-dst" >/dev/null 2>&1 || true
  docker run --rm -v "$work:/w" --entrypoint sh "$image" -c 'rm -rf /w/*' >/dev/null 2>&1 || true
  docker network rm "$id" >/dev/null 2>&1 || true
  docker image rm "$image" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT
fail() { echo "END TO END: FAILED - $*"; exit 1; }

docker build -q -t "$image" "$here" >/dev/null
docker network create "$id" >/dev/null
docker run -d --name "$id-src" --network "$id" -e POSTGRES_PASSWORD=source-pw postgres:15 >/dev/null
docker run -d --name "$id-dst" --network "$id" -e POSTGRES_PASSWORD=target-pw postgres:15 >/dev/null
for c in src dst; do
  for _ in $(seq 60); do docker exec "$id-$c" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 && break; sleep 1; done
done
sql() { docker exec "$id-$1" psql -U postgres -d "$2" -v ON_ERROR_STOP=1 -tAc "$3"; }
for db in invoice_master tenant_1; do sql src postgres "create database $db" >/dev/null; done
sql src tenant_1 "create table invoices(number text); insert into invoices values ('INV-42')" >/dev/null

api="$work/project/api"
mkdir -p "$api/attachments/tenant_1" "$api/keys" "$work/repo" "$work/state" "$work/target" "$work/restore-state"
echo receipt-bytes > "$api/attachments/tenant_1/receipt.txt"
echo key-bytes > "$api/keys/master.key"
echo "SECRET_KEY=x" > "$api/.env"

common=(--rm --network "$id" -e PGUSER=postgres -e BACKUP_REPOSITORY=/repo -e BACKUP_PASSWORD=repo-pass
        -e BACKUP_PING_URL=http://127.0.0.1:9 -v "$work/repo:/repo")
source_side=("${common[@]}" -e PGHOST="$id-src" -e PGPASSWORD=source-pw -v "$work/project:/source/project:ro" -v "$work/state:/state")

docker run "${source_side[@]}" "$image" run || fail "backup"
docker run "${source_side[@]}" "$image" health || fail "health after a good run"
docker run "${source_side[@]}" "$image" verify || fail "verify"
[ "$(sql src postgres "select count(*) from pg_database where datname like 'restore_check_%'")" = 0 ] || fail "verify left databases behind"

docker run "${source_side[@]}" -e BACKUP_PASSWORD=wrong-pass "$image" run && fail "wrong password succeeded"

docker run "${common[@]}" -e PGHOST="$id-dst" -e PGPASSWORD=target-pw -v "$work/target:/target" \
  -v "$work/restore-state:/state" --entrypoint python3 "$image" /opt/yfw/yfw_restore.py || fail "restore"
restored_side=("${common[@]}" -e PGHOST="$id-dst" -e PGPASSWORD=source-pw -v "$work/target:/source/project:ro" -v "$work/restore-state:/state")
docker run "${restored_side[@]}" "$image" run && fail "a restored copy backed up into the original's repository"
docker run "${restored_side[@]}" "$image" resume || fail "resume"
docker run "${restored_side[@]}" "$image" run || fail "backup after resume"

[ "$(sql dst tenant_1 'select number from invoices')" = INV-42 ] || fail "row missing"
docker run --rm -v "$work/target:/t:ro" --entrypoint cat "$image" /t/api/attachments/tenant_1/receipt.txt | grep -q receipt-bytes || fail "attachment missing"
docker run --rm -v "$work/target:/t:ro" --entrypoint cat "$image" /t/api/keys/master.key | grep -q key-bytes || fail "key missing"
# the old server's password is in force, matching the restored .env
docker run --rm --network "$id" -e PGPASSWORD=source-pw --entrypoint psql "$image" -h "$id-dst" -U postgres -tAc 'select 1' >/dev/null || fail "password not restored"

docker run "${common[@]}" -e PGHOST="$id-dst" -e PGPASSWORD=source-pw -v "$work/target:/target" \
  -v "$work/restore-state:/state" --entrypoint python3 "$image" /opt/yfw/yfw_restore.py && fail "restored over existing databases"
echo "END TO END: OK"
