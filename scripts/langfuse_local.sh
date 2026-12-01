#!/usr/bin/env bash
# Langfuse auto-heberge, en local : rien ne sort du poste.
#
#   ./scripts/langfuse_local.sh up      # demarre (premiere fois : genere secrets et clefs)
#   ./scripts/langfuse_local.sh down    # arrete (les donnees sont conservees)
#   ./scripts/langfuse_local.sh keys    # rappelle les clefs a mettre dans .env
#
# Interface : http://localhost:3100. Secrets et clefs dans docker/langfuse/.env (non versionne).
set -euo pipefail
cd "$(dirname "$0")/.."
DIR=docker/langfuse
ENV="$DIR/.env"
compose() { docker compose -f "$DIR/docker-compose.yml" --env-file "$ENV" "$@"; }

if [ ! -f "$ENV" ]; then
  r() { openssl rand -hex "$1"; }
  cat > "$ENV" <<CONF
# Genere par scripts/langfuse_local.sh le $(date +%F). Ne pas versionner.
SALT=$(r 16)
ENCRYPTION_KEY=$(r 32)
NEXTAUTH_SECRET=$(r 32)
NEXTAUTH_URL=http://localhost:3100
POSTGRES_PASSWORD=$(r 16)
DATABASE_URL=postgresql://postgres:\${POSTGRES_PASSWORD}@postgres:5432/postgres
CLICKHOUSE_PASSWORD=$(r 16)
REDIS_AUTH=$(r 16)
MINIO_ROOT_PASSWORD=$(r 16)
LANGFUSE_S3_EVENT_UPLOAD_SECRET_ACCESS_KEY=\${MINIO_ROOT_PASSWORD}
LANGFUSE_S3_MEDIA_UPLOAD_SECRET_ACCESS_KEY=\${MINIO_ROOT_PASSWORD}
LANGFUSE_S3_BATCH_EXPORT_SECRET_ACCESS_KEY=\${MINIO_ROOT_PASSWORD}
TELEMETRY_ENABLED=false
LANGFUSE_INIT_ORG_ID=agent-data
LANGFUSE_INIT_ORG_NAME="Agent Data"
LANGFUSE_INIT_PROJECT_ID=agent-data
LANGFUSE_INIT_PROJECT_NAME="Agent Data"
LANGFUSE_INIT_PROJECT_PUBLIC_KEY=pk-lf-$(r 12)
LANGFUSE_INIT_PROJECT_SECRET_KEY=sk-lf-$(r 16)
LANGFUSE_INIT_USER_EMAIL=admin@agent-data.local
LANGFUSE_INIT_USER_NAME=admin
LANGFUSE_INIT_USER_PASSWORD=$(r 12)
CONF
  echo "Secrets generes dans $ENV"
fi

keys() {
  # shellcheck disable=SC1090
  . "$ENV"
  echo "A mettre dans .env pour tracer les runs de l'agent :"
  echo "  LANGFUSE_PUBLIC_KEY=$LANGFUSE_INIT_PROJECT_PUBLIC_KEY"
  echo "  LANGFUSE_SECRET_KEY=$LANGFUSE_INIT_PROJECT_SECRET_KEY"
  echo "  LANGFUSE_HOST=http://localhost:3100"
  echo "Interface : http://localhost:3100 ($LANGFUSE_INIT_USER_EMAIL / $LANGFUSE_INIT_USER_PASSWORD)"
}

case "${1:-up}" in
  up)
    compose up -d
    echo "Attente de Langfuse..."
    for _ in $(seq 1 60); do
      curl -sf http://localhost:3100/api/public/health >/dev/null && break
      sleep 5
    done
    keys ;;
  down) compose down ;;
  keys) keys ;;
  *) echo "usage : $0 up|down|keys" >&2; exit 1 ;;
esac
