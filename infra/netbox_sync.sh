#!/bin/bash
# Master NetBox Sync Script
cd /etc/dockerfiles/infra/

LOG_FILE="sync.log"
echo "==========================================" >> $LOG_FILE
echo "STARTING FULL SYNC: $(date)" >> $LOG_FILE

# 1. UniFi Sync (Get Clients & Names)
echo "[1/4] Running UniFi Discovery..." >> $LOG_FILE
python3 discover_unifi.py >> $LOG_FILE 2>&1

# 2. Nmap Scan (Find Ghost Devices/Static IPs)
echo "[2/4] Running Network Audit..." >> $LOG_FILE
python3 scan_to_netbox.py >> $LOG_FILE 2>&1

# 3. Docker Sync (Container Documentation)
echo "[3/4] Running Docker Container Sync..." >> $LOG_FILE
python3 docker_to_netbox.py >> $LOG_FILE 2>&1

# 4. Proxmox Sync (VM & LXC Documentation)
echo "[4/4] Running Proxmox VM Sync..." >> $LOG_FILE
python3 prox_to_netbox.py >> $LOG_FILE 2>&1

echo "FINISHED FULL SYNC: $(date)" >> $LOG_FILE
echo "==========================================" >> $LOG_FILE
