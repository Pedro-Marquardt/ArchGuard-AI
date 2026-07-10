#!/usr/bin/env bash
# Build ArchGuard-AI.
#
# Uso:
#   ./scripts/docker-build.sh          # BuildKit + cache se buildx existir; senão legado
#   ./scripts/docker-build.sh up       # build + sobe em background (via docker-up.sh --build)
#   ./scripts/docker-build.sh legacy   # Dockerfile clássico (sem BuildKit)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

BUILD_MODE=auto
if [[ "${1:-}" == "legacy" ]]; then
  BUILD_MODE=legacy
  shift
fi

# shellcheck source=scripts/lib/compose.sh
source "$ROOT/scripts/lib/compose.sh"

if [[ $# -gt 0 && "$1" == "up" ]]; then
  shift
  exec "$ROOT/scripts/docker-up.sh" --build "$@"
fi

archguard_configure_build "$BUILD_MODE"
archguard_apply_compose_file

if [[ $# -eq 0 ]]; then
  # shellcheck disable=SC2046
  archguard_compose build $(archguard_compose_build_extra_args)
else
  archguard_compose "$@"
fi
