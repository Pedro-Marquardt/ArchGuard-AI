#!/bin/sh
# Cria bucket S3 local (MinIO) para diagramas de auditoria — idempotente.
set -eu

BUCKET="${S3_BUCKET_DIAGRAMS:-archguard-diagrams}"
ENDPOINT="${S3_ENDPOINT_URL:-http://minio:9000}"
ACCESS_KEY="${S3_ACCESS_KEY:-archguard}"
SECRET_KEY="${S3_SECRET_KEY:-archguard}"

echo "→ Inicializando MinIO em ${ENDPOINT} (bucket: ${BUCKET})..."

mc alias set archguard "${ENDPOINT}" "${ACCESS_KEY}" "${SECRET_KEY}" >/dev/null
mc mb --ignore-existing "archguard/${BUCKET}" >/dev/null

echo "✅ MinIO pronto. Bucket: ${BUCKET}/"
