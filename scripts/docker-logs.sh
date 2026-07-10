#!/usr/bin/env bash
# Logs simples dos containers (substitui docker-compose up sem -d).
#
# Uso:
#   ./scripts/docker-logs.sh           # todos os serviços, follow
#   ./scripts/docker-logs.sh app       # só Streamlit
#   ./scripts/docker-logs.sh chromadb  # só ChromaDB
#   ./scripts/docker-logs.sh --tail 50 app
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# shellcheck source=scripts/lib/compose.sh
source "$ROOT/scripts/lib/compose.sh"

unset ARCHGUARD_USE_DEV_COMPOSE ARCHGUARD_USE_BUILDKIT_COMPOSE
archguard_apply_compose_file

TAIL="${ARCHGUARD_LOG_TAIL:-100}"
FOLLOW=1
SERVICE=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --tail)
      TAIL="${2:?informe o número de linhas após --tail}"
      shift 2
      ;;
    --no-follow|-n)
      FOLLOW=0
      shift
      ;;
    all)
      SERVICE=""
      shift
      ;;
    app|chromadb)
      SERVICE="$1"
      shift
      ;;
    -h|--help)
      sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "Serviço desconhecido: $1 (use app, chromadb ou all)" >&2
      exit 1
      ;;
  esac
done

ARGS=(logs --tail="$TAIL")
if [[ "$FOLLOW" -eq 1 ]]; then
  ARGS+=(-f)
fi
if [[ -n "$SERVICE" ]]; then
  ARGS+=("$SERVICE")
fi

archguard_compose "${ARGS[@]}"
