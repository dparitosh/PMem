#!/usr/bin/env bash
set -Eeuo pipefail
[[ "$(id -u)" -eq 0 ]] || { echo 'Run this installer as root.' >&2; exit 1; }
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
source "$ROOT/deploy/infra/linux/common.sh"
ENV_FILE="${1:-$ROOT/.env.local}"
SERVICE_USER="${2:-eif}"
getent passwd "$SERVICE_USER" >/dev/null || { echo "Service account does not exist: $SERVICE_USER (pass the account name as the second argument)" >&2; exit 1; }
SERVICE_GROUP="$(id -gn "$SERVICE_USER")"
eif_load_env "$ENV_FILE"
for path in "$ROOT/logs" "${ARTIFACT_STORAGE:-}" "${EIF_SPARK_OUTPUT_ROOT:-}"; do
  [[ -n "$path" && "$path" = /* ]] || { echo 'ROOT, ARTIFACT_STORAGE and EIF_SPARK_OUTPUT_ROOT must be absolute paths.' >&2; exit 1; }
  install -d -o "$SERVICE_USER" -g "$SERVICE_GROUP" -m 0750 "$path"
done
# The unit was named depo.service before the EIF rename: stop and remove it so only eif.service runs.
legacy_unit=/etc/systemd/system/depo.service
if [[ -f "$legacy_unit" ]]; then
  systemctl disable --now depo.service || true
  rm -f "$legacy_unit"
fi
unit=/etc/systemd/system/eif.service
sed   -e "s|__EIF_USER__|$SERVICE_USER|g"   -e "s|__EIF_GROUP__|$SERVICE_GROUP|g"   -e "s|__EIF_ROOT__|$ROOT|g"   -e "s|__ARTIFACT_STORAGE__|$ARTIFACT_STORAGE|g"   -e "s|__SPARK_OUTPUT_ROOT__|$EIF_SPARK_OUTPUT_ROOT|g"   "$ROOT/deploy/infra/linux/systemd/eif.service.template" > "$unit"
chmod 0644 "$unit"
systemd-analyze verify "$unit"
systemctl daemon-reload
systemctl enable eif.service
echo 'Installed and enabled eif.service. Start it with: sudo systemctl start eif.service'
