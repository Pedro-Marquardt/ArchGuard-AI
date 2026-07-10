#!/bin/sh
# Habilita o engine KV v2 "archguard" no Vault dev (idempotente).
set -eu

echo "→ Inicializando Vault em ${VAULT_ADDR}..."

vault secrets enable -path=archguard kv-v2 2>/dev/null || true

echo "✅ Vault pronto. Engine KV v2: archguard/"
echo "   Popule chaves: ./scripts/vault-seed.sh"
