#!/usr/bin/env bash
# Demo (Task 3.2): a worker is killed in the middle of a job; another worker finishes it.
#
#   docker compose up -d --scale worker=3
#   ./scripts/demo_kill_worker.sh
#
# 1. starts a crawl of the local fault site, which has a page that takes 8 s to answer (/fault/slow)
# 2. waits until a worker is busy with that page (its heartbeat in Redis says so)
# 3. `docker kill`s exactly that worker container
# 4. RabbitMQ gives the unacknowledged job to another worker, which finishes it
# 5. shows the result: one row, status done, attempts = 2, finished by a different worker
set -euo pipefail
cd "$(dirname "$0")/.."

psql() { docker compose exec -T postgres psql -U "${POSTGRES_USER:-scraper}" -d "${POSTGRES_DB:-scraper}" "$@"; }

echo "== workers before:"; docker compose ps worker --format '   {{.Name}}  ({{.Status}})'
crawl=$(docker compose exec -T api python -m scraper.admin crawl start --site faults 2>/dev/null | tail -1)
echo "== started crawl $crawl"

victim=""
for _ in $(seq 1 60); do
  victim=$(docker compose exec -T redis sh -c \
    'for k in $(redis-cli --scan --pattern "worker:alive:*"); do redis-cli get "$k"; done' \
    | grep '/fault/slow' | sed -E 's/.*"hostname": "([^"]+)".*/\1/' | head -1 || true)
  [ -n "$victim" ] && break
  sleep 0.5
done
[ -n "$victim" ] || { echo "no worker picked up /fault/slow"; exit 1; }

name=$(docker ps --filter "id=$victim" --format '{{.Names}}')
echo "== $name ($victim) is fetching /fault/slow -> docker kill"
docker kill "$victim" >/dev/null

echo "== waiting for the crawl to finish..."
for _ in $(seq 1 120); do
  status=$(psql -tAc "select status from crawls where id='$crawl'")
  [ "$status" = "finished" ] && break
  sleep 1
done

echo "== /fault/slow in crawl $crawl:"
psql -c "select url, status, attempts, worker as finished_by, outcome
         from crawl_urls where crawl_id='$crawl' and url like '%/fault/slow'"
echo "   killed worker was: $victim"
echo "== rows for this URL (must be exactly 1): $(psql -tAc "select count(*) from crawl_urls where crawl_id='$crawl' and url like '%/fault/slow'")"
echo "== restart the killed worker: docker compose up -d --scale worker=3"
