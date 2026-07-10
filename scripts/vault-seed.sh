#!/usr/bin/env bash
# Envia chaves do .env para o Vault local (engine archguard/).
#
# Uso:
#   ./scripts/docker-up.sh          # sobe vault + app
#   ./scripts/vault-seed.sh           # grava OPENAI_API_KEY etc. no Vault
#
# Paths criados: archguard/openai, archguard/anthropic, ...
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi

VAULT_ADDR="${VAULT_ADDR:-http://localhost:8200}"
VAULT_TOKEN="${VAULT_TOKEN:-${VAULT_DEV_ROOT_TOKEN:-dev-root-token}}"

if ! command -v vault &>/dev/null; then
  echo "vault CLI não encontrado — usando container archguard-vault..."
  docker exec -e VAULT_ADDR=http://127.0.0.1:8200 -e VAULT_TOKEN="$VAULT_TOKEN" archguard-vault \
    vault "$@" 2>/dev/null && exit 0 || true

  _put() {
    local path="$1"
    local key="$2"
    local value="$3"
    [[ -z "$value" ]] && return 0
    docker exec -e VAULT_ADDR=http://127.0.0.1:8200 -e VAULT_TOKEN="$VAULT_TOKEN" archguard-vault \
      vault kv put "archguard/${path}" "${key}=${value}"
    echo "  ✓ archguard/${path}"
  }

  _put openai api_key "${OPENAI_API_KEY:-}"
  _put anthropic api_key "${ANTHROPIC_API_KEY:-}"
  _put bedrock bedrock_token "${AWS_BEARER_TOKEN_BEDROCK:-}"
  exit 0
fi

export VAULT_ADDR VAULT_TOKEN

_put() {
  local path="$1"
  local key="$2"
  local value="$3"
  [[ -z "$value" ]] && return 0
  vault kv put "archguard/${path}" "${key}=${value}"
  echo "  ✓ archguard/${path}"
}

echo "→ Enviando segredos do .env para Vault (${VAULT_ADDR})..."
_put openai api_key "${OPENAI_API_KEY:-}"
_put anthropic api_key "${ANTHROPIC_API_KEY:-}"
_put bedrock bedrock_token "${AWS_BEARER_TOKEN_BEDROCK:-}"
echo "✅ Concluído. Na sidebar: Fonte → Secrets Manager (Vault), path archguard/<provider>"
