import os
import urllib.request
import subprocess

import sys

# Ensure .venv/Scripts is in PATH
scripts_dir = os.path.dirname(sys.executable)
os.environ["PATH"] = f"{scripts_dir}{os.pathsep}{os.environ.get('PATH', '')}"

# Bounding box for Coimbatore region
BBOX = "10.65,76.95,11.24,77.36" # south,west,north,east
query = f'[out:xml][timeout:180];(way[highway~"^(trunk|primary|secondary|tertiary)$"]({BBOX});node(w););out body;'
OSM_URL = 'http://overpass-api.de/api/interpreter?data=' + urllib.parse.quote(query)
OSM_FILE = "campus.osm.xml"
NET_FILE = "campus.net.xml"

def download_osm():
    print(f"Downloading OSM Map for bbox {BBOX}...")
    try:
        req = urllib.request.Request(
            OSM_URL, 
            data=None, 
            headers={'User-Agent': 'ResilientPathBot/1.0'}
        )
        with urllib.request.urlopen(req) as response, open(OSM_FILE, 'wb') as out_file:
            out_file.write(response.read())
        print(f"Successfully downloaded {OSM_FILE}")
    except Exception as e:
        print(f"Failed to download map: {e}")
        exit(1)

def run_netconvert():
    print("Converting OSM to SUMO Network...")
    cmd = [
        "netconvert",
        "--osm-files", OSM_FILE,
        "-o", NET_FILE,
        "--geometry.remove",
        "--ramps.guess",
        "--junctions.join",
        "--tls.guess-signals",
        "--tls.discard-simple",
        "--tls.join",
        "--output.original-names",
        "--osm.elevation",
        "--tls.default-type", "actuated"
    ]
    try:
        subprocess.run(cmd, check=True)
        print(f"Network {NET_FILE} created successfully.")
    except Exception as e:
        print(f"netconvert failed: {e}")
        print("Please ensure Eclipse SUMO is installed and in your PATH.")
        exit(1)

def run_random_trips():
    print("Generating Background Traffic...")
    # Typically 80 vehicles/km2 on a 3x3km = 9km2 means ~720 vehicles.
    # period = 1 vehicle every 2 seconds for a simulation of 3600 seconds -> ~1800 vehicles.
    # Assuming SUMO_HOME is set
    trip_script = os.path.join(os.path.dirname(os.path.dirname(sys.executable)), "Lib", "site-packages", "sumo", "tools", "randomTrips.py")
    if not os.path.exists(trip_script):
        print(f"Could not find randomTrips.py at {trip_script}. Using 'randomTrips.py' from path.")
        trip_script = "randomTrips.py"
    
    cmd = [
        "python", trip_script,
        "-n", NET_FILE,
        "-r", "campus.rou.xml",
        "-e", "7200", # 2 hours
        "-p", "1.5",  # 1 trip every 1.5 seconds ~ 4800 trips over 2 hours
        "--fringe-factor", "10"
    ]
    try:
        subprocess.run(cmd, check=True)
        print("Background traffic campus.rou.xml generated successfully.")
    except Exception as e:
        print(f"randomTrips.py failed: {e}")
        print("Make sure you have python available and randomTrips.py in access.")

if __name__ == "__main__":
    download_osm()
    run_netconvert()
    run_random_trips()
