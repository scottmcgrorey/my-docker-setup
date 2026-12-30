import json, os, re, ssl, threading, time, urllib.request
import paho.mqtt.client as mqtt
from prometheus_client import Gauge, Counter, start_http_server

MQTT_HOST = os.getenv("MQTT_HOST", "mqtt")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MQTT_TOPIC = os.getenv("MQTT_TOPIC", "weather/ambient")
METRICS_PORT = int(os.getenv("METRICS_PORT", "9105"))
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "30"))

HA_URL = os.getenv("HA_URL", "http://10.10.1.31:8123/api").rstrip("/")
HA_TOKEN = os.getenv("HA_TOKEN", "")
PVE_NODES = [u.strip().rstrip("/") for u in os.getenv("PVE_NODES", "https://10.10.1.21:8006").split(",") if u.strip()]
PVE_AUTH = os.getenv("PVE_AUTH", "")
PLEX_URL = os.getenv("PLEX_URL", "http://10.10.1.11:32400").rstrip("/")
PLEX_TOKEN = os.getenv("PLEX_TOKEN", "")

ssl_ctx = ssl._create_unverified_context()

# Weather metrics (dynamic + standard)
weather_gauges = {}
msg_counter = Counter("weather_messages_total", "Total weather MQTT messages received")
last_update = Gauge("weather_last_update_timestamp_seconds", "Unix timestamp of last weather update")
last_direct_ecowitt_ts = 0.0

# Proxmox metrics
pve_node_up = Gauge("proxmox_node_up", "Proxmox node online (1=online, 0=offline)", ["node"])
pve_node_cpu = Gauge("proxmox_node_cpu_percent", "Proxmox node CPU usage percent", ["node"])
pve_node_mem_pct = Gauge("proxmox_node_memory_percent", "Proxmox node RAM usage percent", ["node"])
pve_node_mem_used = Gauge("proxmox_node_memory_used_gb", "Proxmox node RAM used GB", ["node"])
pve_node_mem_total = Gauge("proxmox_node_memory_total_gb", "Proxmox node RAM total GB", ["node"])
pve_node_uptime = Gauge("proxmox_node_uptime_seconds", "Proxmox node uptime seconds", ["node"])
pve_node_disk_pct = Gauge("proxmox_node_disk_percent", "Proxmox node root disk usage percent", ["node"])
pve_vms_running = Gauge("proxmox_vms_running", "Running QEMU VMs on node", ["node"])
pve_lxcs_running = Gauge("proxmox_lxcs_running", "Running LXCs on node", ["node"])
pve_cluster_online = Gauge("proxmox_cluster_nodes_online", "Total online Proxmox cluster nodes")
pve_cluster_total = Gauge("proxmox_cluster_nodes_total", "Total configured Proxmox cluster nodes")

# Plex metrics
plex_up = Gauge("plex_up", "Plex Media Server reachable (1=up, 0=down)")
plex_streams = Gauge("plex_active_streams", "Active Plex playback sessions")
plex_transcode = Gauge("plex_transcode_streams", "Active Plex transcoding sessions")
plex_direct_play = Gauge("plex_direct_play_streams", "Active Plex direct play sessions")
plex_bw_kbps = Gauge("plex_bandwidth_kbps", "Total active Plex streaming bandwidth kbps")
plex_lib_items = Gauge("plex_library_items", "Total items in Plex library section", ["library", "type"])

mqtt_client = None

HA_WEATHER_MAP = {
    "sensor.roof_temperature": "tempf",
    "sensor.roof_feels_like": "feelslike",
    "sensor.roof_dew_point": "dewpoint",
    "sensor.roof_humidity": "humidity",
    "sensor.roof_relative_pressure": "baromrelin",
    "sensor.roof_wind_speed": "windspeedmph",
    "sensor.roof_wind_gust": "windgustmph",
    "sensor.roof_max_daily_gust": "maxdailygust",
    "sensor.roof_hourly_rain": "hourlyrainin",
    "sensor.roof_daily_rain": "dailyrainin",
    "sensor.roof_uv_index": "uv",
    "sensor.roof_solar_radiation": "solarradiation",
    "sensor.roof_indoor_temperature": "tempinf",
    "sensor.roof_indoor_humidity": "humidityin",
}

def sanitize(name: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9_]", "_", name.lower()).strip("_")
    return f"weather_{clean}"

def record_weather(key: str, val):
    if isinstance(val, bool):
        num = 1.0 if val else 0.0
    elif isinstance(val, (int, float)):
        num = float(val)
    elif isinstance(val, str):
        try:
            num = float(val)
        except ValueError:
            return
    else:
        return
    mname = sanitize(key)
    if mname not in weather_gauges:
        weather_gauges[mname] = Gauge(mname, f"Weather station metric: {key}")
    weather_gauges[mname].set(num)

def post_ha_state(entity_id: str, state, attributes: dict):
    if not HA_TOKEN:
        return
    try:
        req = urllib.request.Request(
            f"{HA_URL}/states/{entity_id}",
            data=json.dumps({"state": str(state), "attributes": attributes}).encode(),
            headers={"Authorization": f"Bearer {HA_TOKEN}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=4):
            pass
    except Exception:
        pass

def mqtt_pub(topic: str, payload: dict):
    try:
        if mqtt_client and mqtt_client.is_connected():
            mqtt_client.publish(topic, json.dumps(payload), retain=True)
    except Exception:
        pass

def poll_ha_weather():
    global last_direct_ecowitt_ts
    # If direct ecowitt2mqtt pushed within the last 90s, prefer direct push
    if time.time() - last_direct_ecowitt_ts < 90:
        return
    if not HA_TOKEN:
        return
    try:
        req = urllib.request.Request(f"{HA_URL}/states", headers={"Authorization": f"Bearer {HA_TOKEN}"})
        states = json.loads(urllib.request.urlopen(req, timeout=5).read())
        payload = {}
        for s in states:
            eid = s.get("entity_id", "")
            if eid in HA_WEATHER_MAP:
                try:
                    val = float(s.get("state"))
                    k = HA_WEATHER_MAP[eid]
                    record_weather(k, val)
                    payload[k] = round(val, 3)
                except (ValueError, TypeError):
                    pass
        if payload:
            last_update.set(time.time())
            mqtt_pub(f"{MQTT_TOPIC}/ha_sync", payload)
            print(f"[weather-ha] synced {len(payload)} sensors (temp={payload.get('tempf')}F)", flush=True)
    except Exception as e:
        print(f"[weather-ha] err: {e}", flush=True)

def poll_proxmox():
    if not PVE_AUTH:
        return
    nodes_data = None
    vms_data = []
    for base in PVE_NODES:
        try:
            hdrs = {"Authorization": PVE_AUTH}
            req = urllib.request.Request(f"{base}/api2/json/nodes", headers=hdrs)
            nodes_data = json.loads(urllib.request.urlopen(req, context=ssl_ctx, timeout=5).read())["data"]
            req2 = urllib.request.Request(f"{base}/api2/json/cluster/resources?type=vm", headers=hdrs)
            vms_data = json.loads(urllib.request.urlopen(req2, context=ssl_ctx, timeout=5).read())["data"]
            break
        except Exception:
            continue
    if not nodes_data:
        print("[proxmox] unable to reach any PVE node", flush=True)
        return

    vm_counts = {}
    lxc_counts = {}
    for g in vms_data:
        nd = g.get("node", "")
        if g.get("status") == "running":
            if g.get("type") == "qemu":
                vm_counts[nd] = vm_counts.get(nd, 0) + 1
            elif g.get("type") == "lxc":
                lxc_counts[nd] = lxc_counts.get(nd, 0) + 1

    online = 0
    summary = {}
    for n in nodes_data:
        name = n["node"]
        is_up = 1 if n.get("status") == "online" else 0
        online += is_up
        cpu_pct = round(n.get("cpu", 0.0) * 100.0, 2) if is_up else 0.0
        mem_used = n.get("mem", 0) if is_up else 0
        mem_max = n.get("maxmem", 0) or 1
        mem_pct = round((mem_used / mem_max) * 100.0, 2) if is_up else 0.0
        uptime = n.get("uptime", 0) if is_up else 0

        pve_node_up.labels(node=name).set(is_up)
        pve_node_cpu.labels(node=name).set(cpu_pct)
        pve_node_mem_pct.labels(node=name).set(mem_pct)
        pve_node_mem_used.labels(node=name).set(round(mem_used / (1024**3), 2))
        pve_node_mem_total.labels(node=name).set(round(mem_max / (1024**3), 2))
        disk_used = n.get("disk", 0) if is_up else 0
        disk_max = n.get("maxdisk", 0) or 1
        disk_pct = round((disk_used / disk_max) * 100.0, 1) if is_up else 0.0
        uptime_days = round(uptime / 86400.0, 2) if is_up else 0.0

        pve_node_uptime.labels(node=name).set(uptime)
        pve_node_disk_pct.labels(node=name).set(disk_pct)
        pve_vms_running.labels(node=name).set(vm_counts.get(name, 0))
        pve_lxcs_running.labels(node=name).set(lxc_counts.get(name, 0))

        # Keep Home Assistant sensors fresh for existing Foxtail dashboard!
        post_ha_state(f"sensor.proxmox_{name}_cpu", cpu_pct, {"unit_of_measurement": "%", "friendly_name": f"{name} CPU"})
        post_ha_state(f"sensor.proxmox_{name}_memory", mem_pct, {"unit_of_measurement": "%", "friendly_name": f"{name} Memory"})
        post_ha_state(f"sensor.proxmox_{name}_disk", disk_pct, {"unit_of_measurement": "%", "friendly_name": f"{name} Root Disk"})
        post_ha_state(f"sensor.proxmox_{name}_uptime", uptime_days, {"unit_of_measurement": "days", "friendly_name": f"{name} Uptime"})
        post_ha_state(f"sensor.proxmox_{name}_status", n.get("status", "offline"), {"friendly_name": f"{name} Status"})
        summary[name] = {"status": n.get("status"), "cpu": cpu_pct, "mem_pct": mem_pct, "vms": vm_counts.get(name, 0), "lxcs": lxc_counts.get(name, 0)}

    pve_cluster_online.set(online)
    pve_cluster_total.set(len(nodes_data))
    mqtt_pub("homelab/proxmox", {"nodes_online": online, "nodes_total": len(nodes_data), "nodes": summary})
    print(f"[proxmox] synced {online}/{len(nodes_data)} nodes", flush=True)

last_lib_poll = 0.0
def poll_plex():
    global last_lib_poll
    if not PLEX_TOKEN:
        return
    hdrs = {"X-Plex-Token": PLEX_TOKEN, "Accept": "application/json"}
    try:
        req = urllib.request.Request(f"{PLEX_URL}/status/sessions", headers=hdrs)
        data = json.loads(urllib.request.urlopen(req, timeout=5).read()).get("MediaContainer", {})
        sessions = data.get("Metadata", []) or []
        total = len(sessions)
        trans = 0
        dplay = 0
        bw = 0
        for s in sessions:
            if "TranscodeSession" in s:
                trans += 1
            else:
                dplay += 1
            sess = s.get("Session") or {}
            try:
                bw += int(sess.get("bandwidth", 0))
            except (ValueError, TypeError):
                pass

        plex_up.set(1)
        plex_streams.set(total)
        plex_transcode.set(trans)
        plex_direct_play.set(dplay)
        plex_bw_kbps.set(bw)
        post_ha_state("sensor.plex_active_streams", total, {"unit_of_measurement": "streams", "friendly_name": "Plex Active Streams", "bandwidth_kbps": bw})
        post_ha_state("sensor.plex_status", "online", {"friendly_name": "Plex Status"})

        # Refresh library counts every 5 minutes
        libs_out = {}
        if time.time() - last_lib_poll > 300:
            req2 = urllib.request.Request(f"{PLEX_URL}/library/sections", headers=hdrs)
            secs = json.loads(urllib.request.urlopen(req2, timeout=5).read()).get("MediaContainer", {}).get("Directory", []) or []
            for sec in secs:
                key = sec.get("key")
                title = sec.get("title", key)
                stype = sec.get("type", "unknown")
                req3 = urllib.request.Request(f"{PLEX_URL}/library/sections/{key}/all?X-Plex-Container-Start=0&X-Plex-Container-Size=0", headers=hdrs)
                cnt = json.loads(urllib.request.urlopen(req3, timeout=5).read()).get("MediaContainer", {}).get("totalSize", 0)
                plex_lib_items.labels(library=title, type=stype).set(cnt)
                libs_out[title] = cnt
                if stype == "movie":
                    post_ha_state("sensor.plex_movies_count", cnt, {"friendly_name": "Plex Movies"})
                elif stype == "show":
                    post_ha_state("sensor.plex_tv_shows_count", cnt, {"friendly_name": "Plex TV Shows"})
                if stype == "show":
                    req4 = urllib.request.Request(f"{PLEX_URL}/library/sections/{key}/all?type=4&X-Plex-Container-Start=0&X-Plex-Container-Size=0", headers=hdrs)
                    ecnt = json.loads(urllib.request.urlopen(req4, timeout=5).read()).get("MediaContainer", {}).get("totalSize", 0)
                    plex_lib_items.labels(library=f"{title} (Episodes)", type="episode").set(ecnt)
                    libs_out[f"{title} (Episodes)"] = ecnt
            last_lib_poll = time.time()

        mqtt_pub("homelab/plex", {"status": "online", "streams": total, "transcode": trans, "direct_play": dplay, "bandwidth_kbps": bw, "libraries": libs_out or None})
        print(f"[plex] online streams={total} bw={bw}kbps", flush=True)
    except Exception as e:
        plex_up.set(0)
        print(f"[plex] err: {e}", flush=True)

def poll_loop():
    time.sleep(2)
    while True:
        poll_ha_weather()
        poll_proxmox()
        poll_plex()
        time.sleep(POLL_INTERVAL)

def on_connect(client, userdata, flags, reason_code, properties=None):
    print(f"Connected to MQTT {MQTT_HOST}:{MQTT_PORT} (rc={reason_code}), subscribing to {MQTT_TOPIC}", flush=True)
    client.subscribe(MQTT_TOPIC)

def on_message(client, userdata, msg):
    global last_direct_ecowitt_ts
    try:
        raw = msg.payload.decode("utf-8", errors="ignore").strip()
        if not raw or not raw.startswith("{"):
            return
        data = json.loads(raw)
        if isinstance(data, dict):
            for k, v in data.items():
                record_weather(k, v)
            msg_counter.inc()
            now = time.time()
            last_update.set(now)
            last_direct_ecowitt_ts = now
            print(f"[weather-direct] updated {len(data)} metrics from {msg.topic}", flush=True)
    except Exception as e:
        print(f"Error processing {msg.topic}: {e}", flush=True)

start_http_server(METRICS_PORT)
print(f"Unified Homelab Telemetry exporter listening on :{METRICS_PORT}/metrics", flush=True)

threading.Thread(target=poll_loop, daemon=True).start()

mqtt_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="homelab-telemetry-exporter")
mqtt_client.on_connect = on_connect
mqtt_client.on_message = on_message
while True:
    try:
        mqtt_client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
        mqtt_client.loop_forever()
    except Exception as e:
        print(f"MQTT connection error: {e}, retrying in 5s...", flush=True)
        time.sleep(5)
