#!/bin/sh
ip route add 10.10.10.0/24 via 10.10.1.1 dev eth0 2>/dev/null || true
ip route add 10.20.1.0/24 via 10.10.1.1 dev eth0 2>/dev/null || true
exec orb-agent run -c /opt/orb/agent.yaml
