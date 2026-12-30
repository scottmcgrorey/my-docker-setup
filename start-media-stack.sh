#!/usr/bin/env bash
set -euo pipefail

BASE_DIR="/dockerfiles"

# Shared external networks used across stacks
NETWORKS=("proxy_net" "media_net" "automation_net")

# All 8 live stacks in strict dependency order:
# 1. networking          -> VPN (gluetun), nginx-proxy, cloudflared, headscale, qbittorrent
# 2. infra               -> authentik, netbox, vaultwarden, homepage, watchtower
# 3. diode               -> NetBox Diode discovery (depends on netbox in infra)
# 4. automation          -> creates automation_monitoring_net (prometheus, grafana, komodo, mqtt, ignition)
# 5. homelab-essentials  -> attaches to automation_monitoring_net (paperless, kavita, bazarr, exporters, etc.)
# 6. arr-management      -> prowlarr, seerr, jellyfin
# 7. arr-library         -> sonarr, radarr, lidarr, audiobookshelf, mylar3, tautulli, maintainerr
# 8. data-cloud          -> nextcloud, immich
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

echo "--> Synchronizing External Networks..."
for net in "${NETWORKS[@]}"; do
    if docker network inspect "$net" >/dev/null 2>&1; then
        echo "    Network $net ready."
    else
        docker network create "$net" >/dev/null
        echo "    Created network: $net"
    fi
done

echo "--- Starting Homelab Docker Stacks ---"

for STACK in "${STACKS[@]}"; do
    STACK_DIR="$BASE_DIR/$STACK"
    if [ ! -d "$STACK_DIR" ]; then
        echo " [!] Warning: Directory $STACK_DIR not found. Skipping..."
        continue
    fi

    if ! FILE="$(find_compose_file "$STACK_DIR")"; then
        echo " [!] Warning: No compose file found in $STACK_DIR. Skipping..."
        continue
    fi

    echo "--> Deploying $STACK ($FILE)..."
    (cd "$STACK_DIR" && docker compose -f "$FILE" up -d --remove-orphans)

    # Bounded wait for Gluetun VPN health after networking
    if [ "$STACK" = "networking" ]; then
        echo "    [WAIT] Verifying Gluetun VPN health (max 90s)..."
        elapsed=0
        while [ "$elapsed" -lt 90 ]; do
            status="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' gluetun 2>/dev/null || echo 'unknown')"
            if [ "$status" = "healthy" ]; then
                echo "    [OK] VPN tunnel healthy."
                break
            fi
            sleep 3
            elapsed=$((elapsed + 3))
        done
        if [ "$elapsed" -ge 90 ]; then
            echo "    [WARN] Gluetun not yet healthy after 90s; continuing remaining stacks."
        fi
    fi

    # Allow databases/Authentik to initialize and refresh nginx-proxy upstream IP cache
    if [ "$STACK" = "infra" ]; then
        echo "    [WAIT] Allowing databases and Authentik to initialize..."
        sleep 5
        if docker inspect -f '{{.State.Running}}' nginx-proxy 2>/dev/null | grep -qx true; then
            docker exec nginx-proxy nginx -s reload >/dev/null 2>&1 && echo "    [OK] Reloaded nginx-proxy upstream IPs." || true
        fi
    fi
done

echo "--- All stacks processed! ---"
docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Networks}}"
