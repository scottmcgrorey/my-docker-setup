#!/usr/bin/env bash
set -euo pipefail

BASE_DIR="/dockerfiles"

# All 8 live stacks in strict dependency order
STACKS=(
    "networking"
    "infra"
    "diode"
    "automation"
    "homelab-essentials"
    "arr-management"
    "arr-library"
    "data-cloud"
)

find_compose_file() {
    local dir="$1"
    for name in compose.yml compose.yaml docker-compose.yml docker-compose.yaml; do
        if [ -f "$dir/$name" ]; then
            echo "$name"
            return 0
        fi
    done
    return 1
}

echo "=================================================="
echo " Starting Rolling Update for All Docker Stacks    "
echo "=================================================="

for STACK in "${STACKS[@]}"; do
    STACK_DIR="$BASE_DIR/$STACK"
    if [ ! -d "$STACK_DIR" ]; then
        echo "Warning: Directory $STACK_DIR not found, skipping."
        continue
    fi

    if ! FILE="$(find_compose_file "$STACK_DIR")"; then
        echo "Warning: No compose file found in $STACK_DIR, skipping."
        continue
    fi

    echo ""
    echo "--------------------------------------------------"
    echo " Updating Stack: $STACK ($FILE)"
    echo "--------------------------------------------------"

    # 1. Pull latest remote images (skip locally built images like netbox/weather-prom-exporter)
    (cd "$STACK_DIR" && docker compose -f "$FILE" pull --ignore-buildable)

    # 2. Re-create ONLY containers whose images or configs changed
    (cd "$STACK_DIR" && docker compose -f "$FILE" up -d --remove-orphans)

    # Reload nginx-proxy after infra so Authentik IP changes are picked up immediately
    if [ "$STACK" = "infra" ] && docker inspect -f '{{.State.Running}}' nginx-proxy 2>/dev/null | grep -qx true; then
        docker exec nginx-proxy nginx -s reload >/dev/null 2>&1 && echo "Reloaded nginx-proxy upstream IPs." || true
    fi

    echo "Done updating $STACK."
done

echo ""
echo "=================================================="
echo " Cleaning Up Unused (Pruned) Images               "
echo "=================================================="
docker image prune -f

echo ""
echo "All stacks updated successfully!"
