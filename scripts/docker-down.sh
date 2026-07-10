#!/usr/bin/env bash
# Para os containers do ArchGuard-AI.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# shellcheck source=scripts/lib/compose.sh
source "$ROOT/scripts/lib/compose.sh"

unset ARCHGUARD_USE_DEV_COMPOSE ARCHGUARD_USE_BUILDKIT_COMPOSE
archguard_apply_compose_file

archguard_compose down "$@"
