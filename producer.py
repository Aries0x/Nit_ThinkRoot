import os
import sys
import time
import requests
import xml.etree.ElementTree as ET

try:
    import traci
except ImportError:
    print("Cannot import traci. Please ensure eclipse-sumo is installed.")
    sys.exit(1)

SIM_DIR  = os.path.join(os.path.dirname(__file__), "simulation")
CFG_FILE = os.path.join(SIM_DIR, "campus.sumocfg")
ROU_FILE = os.path.join(SIM_DIR, "bus.rou.xml")

BACKEND_PING_URL  = "http://localhost:8000/ping"
BACKEND_BURST_URL = "http://localhost:8000/burst"

BUS_IDS = [
    "bus_Gandhipuram",
    "bus_Tiruppur",
    "bus_Pollachi",
    "bus_Annur",
    "bus_Singanallur",
]

# Load the edge sequences from bus.rou.xml so we can re-register routes at runtime
def _load_route_edges():
    tree = ET.parse(ROU_FILE)
    edges = {}
    for v in tree.getroot().findall("vehicle"):
        vid = v.attrib.get("id")
        r   = v.find("route")
        if vid and r is not None:
            edges[vid] = r.attrib.get("edges", "").split()
    return edges

ROUTE_EDGES = _load_route_edges()   # { bus_id: [edge, edge, ...] }

# ──────────────────────────────────────────────
# Phase 1: Network Monitor & Adaptive Scaling
# ──────────────────────────────────────────────

class NetworkMonitor:
    def __init__(self):
        self.health_mode = 'A' # A=Good, B=Poor, C=Blackout
        self.last_rtt = 0

    def set_mode(self, mode):
        self.health_mode = mode

net_monitor = NetworkMonitor()
blackout_buffer = []

def send_ping(data, timeout=0.5):
    start = time.time()
    try:
        if isinstance(data, str):
            # Level 2: Compressed string
            resp = requests.post(BACKEND_PING_URL, data=data, 
                                 headers={"Content-Type": "text/plain"}, timeout=timeout)
        else:
            # Level 1: Full JSON
            resp = requests.post(BACKEND_PING_URL, json=data, timeout=timeout)
        
        if resp.status_code == 200:
            res_json = resp.json()
            if "suggested_mode" in res_json:
                net_monitor.set_mode(res_json["suggested_mode"])
            net_monitor.last_rtt = time.time() - start
            return True
    except Exception:
        pass
    
    # We do NOT record failure automatically in manual mode, unless truly disconnected
    # but for simplicity, we keep the blackout trigger if request fails
    return False

def send_burst():
    global blackout_buffer
    if not blackout_buffer:
        return
    try:
        resp = requests.post(BACKEND_BURST_URL, json={"pings": blackout_buffer}, timeout=3.0)
        if resp.status_code == 200:
            res_json = resp.json()
            if "suggested_mode" in res_json:
                net_monitor.set_mode(res_json["suggested_mode"])
            print(f"[{time.strftime('%H:%M:%S')}] Burst sent: {len(blackout_buffer)} points replayed.")
            blackout_buffer = []
            return True
    except Exception:
        print("Burst failed - remaining in current mode.")
        return False

def try_add_vehicle(vid, step):
    edges = ROUTE_EDGES.get(vid)
    if not edges: return
    route_id = f"respawn_{vid}"
    try:
        try: traci.route.add(route_id, edges)
        except Exception: pass
        traci.vehicle.add(vid, routeID=route_id, depart="now",
                           departLane="best", departSpeed="0", typeID="bus_type")
    except Exception: pass

# ──────────────────────────────────────────────

def run_producer():
    print("Starting ResilientPath Producer (Adaptive Scaling v2)...")

    # Add Sumo to path
    scripts_dir = os.path.dirname(sys.executable)
    os.environ["PATH"] = f"{scripts_dir}{os.pathsep}{os.environ.get('PATH', '')}"

    traci.start(["sumo", "-c", CFG_FILE, "--step-length", "1", "--no-warnings"])

    for bid, edges in ROUTE_EDGES.items():
        try: traci.route.add(f"route_{bid}", edges)
        except Exception: pass

    bus_respawn_step = {}
    RESPAWN_DELAY = 5
    step = 0
    last_lite_send = 0

    while True:
        traci.simulationStep()
        time.sleep(0.02) # faster speed
        step += 1
        now = time.time()

        active = set(traci.vehicle.getIDList())

        # Respawn logic
        for bid in BUS_IDS:
            if bid not in active:
                if bid not in bus_respawn_step: bus_respawn_step[bid] = step
                elif step - bus_respawn_step[bid] >= RESPAWN_DELAY:
                    try_add_vehicle(bid, step)
                    bus_respawn_step.pop(bid, None)
            else:
                bus_respawn_step.pop(bid, None)

        # Mode C Recovery: Try to burst if we were in blackout
        if net_monitor.health_mode == 'C' and step % 10 == 0:
            # Probe server health
            if send_ping({"bus_id": "probe", "lat": 0, "lon": 0, "speed": 0, "heading": 0, 
                          "timestamp": now, "mode": "probe"}, timeout=2.0):
                send_burst()

        # Send pings for active buses
        for veh_id in active:
            if "bus" not in veh_id: continue

            x, y = traci.vehicle.getPosition(veh_id)
            lon, lat = traci.simulation.convertGeo(x, y)
            speed = traci.vehicle.getSpeed(veh_id)
            heading = traci.vehicle.getAngle(veh_id)
            
            ping = {
                "bus_id":    veh_id,
                "lat":       round(lat, 6),
                "lon":       round(lon, 6),
                "speed":     round(speed, 2),
                "heading":   round(heading, 1),
                "timestamp": now,
                "mode":      net_monitor.health_mode,
            }

            if net_monitor.health_mode == 'A':
                # Level 1: Full JSON every 1s (every simulation step here)
                send_ping(ping)
            
            elif net_monitor.health_mode == 'B':
                # Level 2: Compressed string every 10s
                if now - last_lite_send >= 10:
                    compressed = f"{veh_id}|{round(lat,6)},{round(lon,6)}"
                    if send_ping(compressed, timeout=1.0):
                        last_lite_send = now

            elif net_monitor.health_mode == 'C':
                # Level 3: Blackout - Store and Forward
                blackout_buffer.append(ping)

        if step % 20 == 0:
            status = f"HEALTH: {net_monitor.health_mode} | RTT: {net_monitor.last_rtt:.3f}s | Buffer: {len(blackout_buffer)}"
            print(f"[{step}s] {status}")

        if traci.simulation.getTime() >= 7200: break

    traci.close()

if __name__ == "__main__":
    run_producer()
