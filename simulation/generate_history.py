import os
import sys
import csv

try:
    import traci
    import sumolib
except ImportError:
    print("Cannot import traci. Please ensure SUMO is installed.")
    sys.exit(1)

CFG_FILE = "campus.sumocfg"
OUT_CSV = "../data/history.csv"

def generate_history():
    print(f"Starting SUMO with {CFG_FILE}...")
    
    # Ensure .venv/Scripts is in PATH
    scripts_dir = os.path.dirname(sys.executable)
    os.environ["PATH"] = f"{scripts_dir}{os.pathsep}{os.environ.get('PATH', '')}"
    
    # Ensure data directory exists
    os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
    
    # Start sumocmd (headless)
    cmd = ["sumo", "-c", CFG_FILE]
    traci.start(cmd)
    
    with open(OUT_CSV, 'w', newline='') as csvfile:
        writer = csv.writer(csvfile)
        writer.writerow(["timestamp", "bus_id", "lat", "lon", "speed", "heading", "time_to_next_stop"])
        
        step = 0
        # Simulation loop up to 7200 seconds / 2 hours
        while step < 7200:
            traci.simulationStep()
            
            # For each bus
            for veh_id in traci.vehicle.getIDList():
                if "bus" in veh_id:
                    # Get Geo position
                    x, y = traci.vehicle.getPosition(veh_id)
                    lon, lat = traci.simulation.convertGeo(x, y)
                    
                    speed = traci.vehicle.getSpeed(veh_id)
                    heading = traci.vehicle.getAngle(veh_id)
                    
                    # Calculate time to next stop using TraCI API or approximate
                    # TraCI can get upcoming stops
                    stops = traci.vehicle.getNextStops(veh_id)
                    time_to_next_stop = -1
                    if stops:
                        # stops are returned as (lane, endPos, stopId, stopFlags, duration, until)
                        # Let's approximate based on distance and current speed if 'until' is not provided
                        next_stop_lane = stops[0][0]
                        # Convert lane_id to edge_id by stripping the lane index
                        next_stop_edge = next_stop_lane.rsplit('_', 1)[0]
                        next_stop_pos = stops[0][1]
                        
                        try:
                            dist = traci.vehicle.getDrivingDistance(veh_id, next_stop_edge, next_stop_pos)
                        except traci.exceptions.TraCIException:
                            # Fallback if edge is somehow disconnected or routing fails
                            dist = sumolib.geomhelper.distance(
                                traci.vehicle.getPosition(veh_id),
                                traci.lane.getShape(next_stop_lane)[-1]
                            )
                        
                        # Add a tiny arbitrary delay if speed is 0 to avoid division by zero
                        curr_speed = max(1.0, speed)
                        time_to_next_stop = dist / curr_speed
                    
                    writer.writerow([step, veh_id, lat, lon, speed, heading, time_to_next_stop])
            
            step += 1
            if step % 1000 == 0:
                print(f"Simulated {step}/7200 seconds...")
            
    traci.close()
    print(f"History generated at {OUT_CSV}")

if __name__ == "__main__":
    generate_history()
