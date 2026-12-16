#!/bin/sh
# Database dump (Phase 2 deliverable): every table of the running system, Phase 1 and Phase 2, in PostgreSQL's
# custom format (compressed; restore with pg_restore). Includes the chunks with their vectors, the knowledge
# graph (kg_*), the questions asked and the model cache. Login accounts are left out (password hashes).
#
#   sh scripts/dump_db.sh                 # -> dumps/recipeai-phase2.dump
#
# Restore into the PostgreSQL of a fresh `docker compose up -d` (the image has pgvector):
#
#   docker compose exec -T postgres pg_restore -U scraper -d scraper --clean --if-exists --no-owner \
#       < dumps/recipeai-phase2.dump
set -eu
cd "$(dirname "$0")/.."
DB_USER="${POSTGRES_USER:-scraper}"
DB_NAME="${POSTGRES_DB:-scraper}"
OUT="dumps/recipeai-phase2.dump"
mkdir -p dumps
docker compose exec -T postgres pg_dump -U "$DB_USER" -d "$DB_NAME" -Fc -Z 6 \
    --exclude-table-data=users > "$OUT"
ls -lh "$OUT"
docker compose exec -T postgres pg_restore --list < "$OUT" | grep -c "TABLE DATA" | xargs echo "tables with data:"
