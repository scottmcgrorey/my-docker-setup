#!/usr/bin/env bash
set -euo pipefail

DOCKER_ROOT="/dockerfiles"

# Exact reverse dependency order of start-media-stack.sh
STACKS=(
    "data-cloud"
    "arr-library"
    "arr-management"
    "homelab-essentials"
    "automation"
    "diode"
    "infra"
    "networking"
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

echo "--- Stopping Homelab Docker Stacks ---"

for STACK in "${STACKS[@]}"; do
    STACK_DIR="$DOCKER_ROOT/$STACK"
    if [ ! -d "$STACK_DIR" ]; then
        echo " [!] Warning: Directory $STACK_DIR not found. Skipping."
        continue
    fi

    if ! FILE="$(find_compose_file "$STACK_DIR")"; then
        echo " [!] Warning: No compose file found in $STACK_DIR. Skipping."
        continue
    fi

    echo "--> Stopping $STACK ($FILE)..."
    (cd "$STACK_DIR" && docker compose -f "$FILE" down)
done

echo "--- All stacks have been stopped! ---"
docker image prune -f

if [ "${1:-}" = "--prune-networks" ]; then
    echo "--> Pruning unused Docker networks..."
    docker network prune -f
fi

echo "--- Cleanup complete! ---"
