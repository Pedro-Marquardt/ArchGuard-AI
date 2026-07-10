#!/usr/bin/env bash
# Sobe ArchGuard-AI em background (evita bug watch_events do docker-compose v1).
#
# Uso:
#   ./scripts/docker-up.sh              # sobe sem rebuild (hot-reload em ./app por padrão)
#   ./scripts/docker-up.sh --build      # rebuild da imagem + sobe
#   ./scripts/docker-up.sh --dev        # legado (no-op; hot-reload já é padrão)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# shellcheck source=scripts/lib/compose.sh
source "$ROOT/scripts/lib/compose.sh"

BUILD=0
DEV=0
ARGS=()
for arg in "$@"; do
  case "$arg" in
    --build) BUILD=1 ;;
    --dev) DEV=1 ;;
    --no-build) ;; # legado: default já é sem rebuild
    *) ARGS+=("$arg") ;;
  esac
done

unset ARCHGUARD_USE_DEV_COMPOSE ARCHGUARD_USE_BUILDKIT_COMPOSE
if [[ "$DEV" -eq 1 ]]; then
  export ARCHGUARD_USE_DEV_COMPOSE=1
fi

if [[ "$BUILD" -eq 1 ]]; then
  archguard_configure_build auto
  archguard_apply_compose_file
  archguard_compose up --build -d "${ARGS[@]}"
else
  # Sem rebuild: nunca usa docker-compose.buildkit.yml (evita build acidental com Dockerfile.buildkit)
  archguard_apply_compose_file
  archguard_compose up -d "${ARGS[@]}"
fi

echo ""
echo "✅ ArchGuard-AI em background (hot-reload em ./app — salve um .py e o Streamlit recarrega)"
echo "   App:      http://localhost:8501"
echo "   ChromaDB: http://localhost:8000"
echo "   Vault:    http://localhost:8200  (Secrets Manager local)"
echo ""
archguard_compose ps
echo ""
echo "Ver logs:  ./scripts/docker-logs.sh"
echo "Parar:     ./scripts/docker-down.sh"
if [[ "$BUILD" -eq 0 ]]; then
  echo "Rebuild:   ./scripts/docker-up.sh --build   (ou ./scripts/docker-build.sh)"
fi
echo "Vault:     ./scripts/vault-seed.sh   (gravar chaves do .env no Secrets Manager local)"
