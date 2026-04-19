import os
import sys
import json
import subprocess
import xml.etree.ElementTree as ET

try:
    import sumolib
except ImportError:
    print("Cannot import sumolib.")
    sys.exit(1)

# Run from simulation/ directory
NET_FILE = "campus.net.xml"
BUS_ROU_FILE = "bus.rou.xml"
ADDITIONAL_FILE = "campus.add.xml"

# Origin: PSG iTech / Neelambur
ORIGIN_LONLAT = (77.0927, 11.0655)

# Each route: dest lonlat, optional single via lonlat
ROUTES = {
    "Gandhipuram": {"dest": (76.9667, 11.0183), "via": (77.0094, 11.0210)},
    "Tiruppur":    {"dest": (77.3411, 11.1085), "via": None},
    "Pollachi":    {"dest": (77.0063, 10.6620), "via": None},
    "Annur":       {"dest": (77.1025, 11.2272), "via": None},
    "Singanallur": {"dest": (77.0268, 10.9945), "via": None},
}

# 5 named stops per route (lat, lon, name, scheduled_time)
STOPS = {
    "bus_Gandhipuram": [
        (11.0505,  77.0505,  "KMCH Hospital", "08:15 AM"),
        (11.0396,  77.0396,  "SITRA / Airport Jn", "08:25 AM"),
        (11.0264,  77.0251,  "Hopes College", "08:35 AM"),
        (11.0210,  77.0094,  "Peelamedu", "08:45 AM"),
        (11.0183,  76.9796,  "Lakshmi Mills", "09:00 AM"),
    ],
    "bus_Tiruppur": [
        (11.1098,  77.1652,  "Kaniyur Toll", "09:30 AM"),
        (11.1190,  77.1855,  "Karumathampatti Jn", "09:45 AM"),
        (11.1600,  77.2300,  "Avinashi Town", "10:05 AM"),
        (11.1500,  77.2900,  "Avinashi Old Bus Stand", "10:20 AM"),
        (11.1085,  77.3411,  "Tiruppur Bus Stand", "10:45 AM"),
    ],
    "bus_Pollachi": [
        (11.0134,  77.0392,  "L&T Bypass", "07:30 AM"),
        (10.9238,  76.9602,  "Madukkarai", "07:50 AM"),
        (10.9328,  76.9859,  "Eachanari Temple", "08:10 AM"),
        (10.8197,  77.0205,  "Kinathukadavu", "08:40 AM"),
        (10.6620,  77.0063,  "Pollachi Bus Stand", "09:20 AM"),
    ],
    "bus_Annur": [
        (11.0718,  77.0384,  "Kalapatti Jn", "07:15 AM"),
        (11.0820,  76.9972,  "Saravanampatti IT Park", "07:30 AM"),
        (11.1150,  77.0300,  "Kovilpalayam", "07:50 AM"),
        (11.1750,  77.0650,  "Mettupalayam Rd", "08:15 AM"),
        (11.2272,  77.1025,  "Annur Bus Stand", "08:45 AM"),
    ],
    "bus_Singanallur": [
        (11.0505,  77.0505,  "KMCH Hospital", "07:45 AM"),
        (11.0264,  77.0251,  "Hopes College", "08:00 AM"),
        (10.9995,  77.0182,  "ESI Hospital", "08:15 AM"),
        (10.9945,  77.0268,  "Singanallur Bus Stand", "08:30 AM"),
        (10.9800,  77.0350,  "Ukkadam", "08:50 AM"),
    ],
}

STOPS_PER_BUS = 10
DWELL_TIME    = 20

# ──────────────────────────────────────────────
def find_edge(net, lon, lat, radius=5000):
    """Return the nearest edge that buses can use."""
    x, y = net.convertLonLat2XY(lon, lat)
    candidates = net.getNeighboringEdges(x, y, r=radius)
    bus_edges  = [e for e, _ in candidates if e.allows("bus")]
    if not bus_edges:
        # Fallback: any edge at all
        all_edges = [e for e, _ in candidates]
        return all_edges[0] if all_edges else None
    # Pick the closest
    bus_edges_with_dist = [(e, d) for e, d in candidates if e.allows("bus")]
    bus_edges_with_dist.sort(key=lambda x: x[1])
    return bus_edges_with_dist[0][0]

# ──────────────────────────────────────────────
def generate():
    print(f"Reading network {NET_FILE}…")
    net = sumolib.net.readNet(NET_FILE)

    origin_edge = find_edge(net, *ORIGIN_LONLAT)
    if origin_edge is None:
        print("ERROR: cannot find edge near Neelambur origin.")
        sys.exit(1)
    print(f"Origin edge: {origin_edge.getID()}")

    # --- Build trip XML ---
    trips_root = ET.Element("routes")
    ET.SubElement(trips_root, "vType", id="bus_type", vClass="bus", color="1,0,0",
                  maxSpeed="25", accel="1.5", decel="3.0")

    for name, info in ROUTES.items():
        dest_lonlat = info["dest"]
        via_lonlat  = info["via"]

        dest_edge = find_edge(net, *dest_lonlat)
        if dest_edge is None:
            print(f"  WARN: no edge found for {name}, skipping.")
            continue

        trip = ET.SubElement(trips_root, "trip",
                             id=f"bus_{name}",
                             type="bus_type",
                             depart="0",
                             to=dest_edge.getID())
        trip.set("from", origin_edge.getID())

        if via_lonlat:
            via_edge = find_edge(net, *via_lonlat)
            if via_edge:
                trip.set("via", via_edge.getID())
                print(f"  {name}: origin -> via {via_edge.getID()} -> {dest_edge.getID()}")
            else:
                print(f"  {name}: origin -> {dest_edge.getID()} (via not found, direct)")
        else:
            print(f"  {name}: origin -> {dest_edge.getID()} (direct shortest)")

    trip_file = "bus.trip.xml"
    ET.ElementTree(trips_root).write(trip_file)
    print(f"\nWrote {trip_file}. Running duarouter…")

    # --- Run duarouter for shortest-path routing ---
    duarouter = os.path.join(
        os.path.dirname(os.path.dirname(sys.executable)),
        "Lib", "site-packages", "sumo", "bin", "duarouter.exe"
    )
    if not os.path.exists(duarouter):
        duarouter = "duarouter"

    subprocess.run([
        duarouter,
        "-n", NET_FILE,
        "--route-files", trip_file,
        "-o", BUS_ROU_FILE,
        "--ignore-errors",
        "--repair",
        "--weights.random-factor", "1",  # no randomisation
    ], check=True)

    # --- Inject dwell stops evenly along each routed path ---
    r_tree = ET.parse(BUS_ROU_FILE)
    root   = r_tree.getroot()

    for vehicle in root.findall("vehicle"):
        route_el = vehicle.find("route")
        if route_el is None:
            continue
        edge_ids   = route_el.get("edges", "").split()
        n          = len(edge_ids)
        if n < 2:
            continue
        spacing    = max(1, n // (STOPS_PER_BUS + 1))
        for j in range(STOPS_PER_BUS):
            idx = (j + 1) * spacing
            if idx < n:
                ET.SubElement(vehicle, "stop",
                              lane=f"{edge_ids[idx]}_0",
                              duration=str(DWELL_TIME),
                              friendlyPos="true")

    r_tree.write(BUS_ROU_FILE)
    ET.ElementTree(ET.Element("additional")).write(ADDITIONAL_FILE)
    print(f"\nWrote {BUS_ROU_FILE} with stops.")

    # --- Export geometry for frontend polylines ---
    geom = {}
    for vehicle in root.findall("vehicle"):
        route_el = vehicle.find("route")
        if route_el is None:
            continue
        path = []
        for eid in route_el.get("edges", "").split():
            try:
                edge  = net.getEdge(eid)
                for x, y in edge.getShape():
                    lon2, lat2 = net.convertXY2LonLat(x, y)
                    path.append([lat2, lon2])
            except Exception:
                pass
        geom[vehicle.get("id")] = path

    frontend_dir = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "frontend"
    )
    routes_json = os.path.join(frontend_dir, "routes.json")
    with open(routes_json, "w") as f:
        json.dump(geom, f)
    print(f"Exported geometry -> {routes_json}")

    # --- Snap named stops onto the actual route polyline ---
    def dist2(a, b):
        """Squared distance between two [lat,lon] points (good enough for snapping)."""
        return (a[0]-b[0])**2 + (a[1]-b[1])**2

    def snap_to_route(route_pts, target_lat, target_lon):
        """Return the route point [lat,lon] closest to (target_lat, target_lon)."""
        best = min(route_pts, key=lambda p: dist2(p, [target_lat, target_lon]))
        return best   # [lat, lon]

    snapped_stops = {}
    for bus_id, stop_list in STOPS.items():
        route_pts = geom.get(bus_id, [])
        if not route_pts:
            snapped_stops[bus_id] = stop_list   # fallback: keep original
            continue
        out = []
        for (slat, slon, name, sched) in stop_list:
            snapped = snap_to_route(route_pts, slat, slon)
            out.append([snapped[0], snapped[1], name, sched])
        snapped_stops[bus_id] = out

    stops_json = os.path.join(frontend_dir, "stops.json")
    with open(stops_json, "w") as f:
        json.dump(snapped_stops, f)
    print(f"Exported snapped stops -> {stops_json}")


if __name__ == "__main__":
    generate()
