from fastapi import FastAPI, BackgroundTasks, WebSocket, WebSocketDisconnect, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel
from typing import List, Dict, Optional
import sqlite3
import json
import asyncio
import numpy as np
import time
import os
import tensorflow as tf

from .db import get_db_connection, init_db

# Initialize database
init_db()

app = FastAPI()

# Verification Logic: Latency Simulation & Manual Mode
# ──────────────────────────────────────────────
DEBUG_LATENCY = 0.0 
current_sim_mode = "A" # Global state for manual override

@app.post("/mode/{mode}")
async def set_mode(mode: str):
    global current_sim_mode
    if mode in ["A", "B", "C"]:
        current_sim_mode = mode
        print(f"Server mode manually changed to: {mode}")
        return {"status": "success", "mode": current_sim_mode}
    return Response(status_code=400, content="Invalid mode")

# Serve frontend static files
FRONTEND_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'frontend')
app.mount('/frontend', StaticFiles(directory=FRONTEND_DIR), name='frontend')

@app.get('/routes')
def get_routes():
    routes_path = os.path.join(FRONTEND_DIR, 'routes.json')
    if os.path.exists(routes_path):
        return FileResponse(routes_path, media_type='application/json')
    return {}

@app.get('/stops')
def get_stops():
    stops_path = os.path.join(FRONTEND_DIR, 'stops.json')
    if os.path.exists(stops_path):
        return FileResponse(stops_path, media_type='application/json')
    return {}

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Load LSTM if exists
MODEL_PATH = os.path.join(os.path.dirname(__file__), "model.keras")
model = None
try:
    if os.path.exists(MODEL_PATH):
        model = tf.keras.models.load_model(MODEL_PATH)
except Exception as e:
    print(f"Could not load model: {e}")

class Ping(BaseModel):
    bus_id: str
    lat: float
    lon: float
    speed: float
    heading: float
    timestamp: float
    mode: str

class Burst(BaseModel):
    pings: List[Ping]

class ConnectionManager:
    def __init__(self):
        self.active_connections: List[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        self.active_connections.remove(websocket)

    async def broadcast(self, message: dict):
        for connection in self.active_connections:
            try:
                await connection.send_json(message)
            except:
                pass 

manager = ConnectionManager()

# In-memory buffer for LSTM and Shadow Simulation
# { bus_id: { 'history': [Last 5 Pings], 'last_seen': timestamp, 'last_ping': Ping } }
bus_registry: Dict[str, dict] = {}

def update_bus_registry(p: Ping):
    if p.bus_id not in bus_registry:
        bus_registry[p.bus_id] = {'history': [], 'last_seen': 0, 'last_ping': None}
    
    reg = bus_registry[p.bus_id]
    reg['history'].append(p)
    if len(reg['history']) > 5:
        reg['history'].pop(0)
    
    reg['last_seen'] = time.time()
    reg['last_ping'] = p

    eta = -1.0
    if model is not None and len(reg['history']) == 5:
        features = [[ping.lat, ping.lon, ping.speed, ping.heading] for ping in reg['history']]
        X = np.array([features])
        try:
            eta = float(model.predict(X, verbose=0)[0][0])
        except:
            pass
    return eta

async def shadow_simulation_loop():
    """ Runs server-side projection for buses in Blackout (Mode C) """
    while True:
        await asyncio.sleep(1.0)
        now = time.time()
        
        # Only predict if global mode is C (Manual Blackout)
        if current_sim_mode != "C":
            continue

        for bus_id, reg in bus_registry.items():
            last_p = reg.get('last_ping')
            # If we haven't seen a real ping in > 1.5s, run shadow projection
            if last_p and (now - reg['last_seen'] > 1.5):
                # Simple Dead Reckoning on server
                # dist = speed * time
                dt = now - reg['last_seen']
                dist_m = last_p.speed * dt
                heading_rad = np.radians(90 - last_p.heading)
                
                dlat = (dist_m * np.sin(heading_rad)) / 111111
                dlon = (dist_m * np.cos(heading_rad)) / (111111 * np.cos(np.radians(last_p.lat)))
                
                pred_lat = last_p.lat + dlat
                pred_lon = last_p.lon + dlon
                
                # Update history with predicted point to keep LSTM sliding
                pred_ping = Ping(
                    bus_id=bus_id,
                    lat=pred_lat,
                    lon=pred_lon,
                    speed=last_p.speed,
                    heading=last_p.heading,
                    timestamp=now,
                    mode="C_PRED"
                )
                
                # We don't call update_bus_registry here to avoid infinite feedback,
                # we just calculate ETA for the broadcast
                features = [[ping.lat, ping.lon, ping.speed, ping.heading] for ping in reg['history']]
                # Replace last slot with prediction for LSTM
                features[-1] = [pred_lat, pred_lon, last_p.speed, last_p.heading]
                
                eta = -1.0
                if model is not None:
                    try:
                        X = np.array([features])
                        eta = float(model.predict(X, verbose=0)[0][0])
                    except: pass

                msg = {
                    "type": "update",
                    "bus_id": bus_id,
                    "lat": pred_lat,
                    "lon": pred_lon,
                    "speed": last_p.speed,
                    "heading": last_p.heading,
                    "timestamp": now,
                    "mode": "C_PRED",
                    "eta": eta
                }
                await manager.broadcast(msg)

@app.on_event("startup")
async def startup_event():
    asyncio.create_task(shadow_simulation_loop())

def insert_pings_background(pings: List[Ping]):
    conn = get_db_connection()
    c = conn.cursor()
    now = time.time()
    for p in pings:
        c.execute(
            "INSERT INTO location_pings (bus_id, lat, lon, speed, heading, timestamp, received_at, mode) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (p.bus_id, p.lat, p.lon, p.speed, p.heading, p.timestamp, now, p.mode)
        )
    conn.commit()
    conn.close()

@app.post("/ping")
async def receive_ping(request: Request, background_tasks: BackgroundTasks):
    if DEBUG_LATENCY > 0:
        await asyncio.sleep(DEBUG_LATENCY)

    content_type = request.headers.get("Content-Type")
    if content_type == "text/plain":
        body = await request.body()
        raw_text = body.decode()
        try:
            bid, coords = raw_text.split('|')
            lat_s, lon_s = coords.split(',')
            ping = Ping(
                bus_id=bid,
                lat=float(lat_s),
                lon=float(lon_s),
                speed=0, heading=0, timestamp=time.time(), mode="B"
            )
        except Exception as e:
            return Response(status_code=400, content=f"Malformed LITE ping: {e}")
    else:
        try:
            data = await request.json()
            if data.get("mode") == "probe":
                return {"status": "ok", "mode": "probe_ack", "suggested_mode": current_sim_mode}
            ping = Ping(**data)
        except Exception as e:
            return Response(status_code=400, content=f"Malformed JSON ping: {e}")

    background_tasks.add_task(insert_pings_background, [ping])
    eta = update_bus_registry(ping) # Changed from update_bus_state_and_predict
    
    msg = {
        "type": "update",
        "bus_id": ping.bus_id,
        "lat": ping.lat,
        "lon": ping.lon,
        "speed": ping.speed,
        "heading": ping.heading,
        "timestamp": ping.timestamp,
        "mode": ping.mode,
        "eta": eta
    }
    await manager.broadcast(msg)
    return {"status": "ok", "suggested_mode": current_sim_mode}

@app.post("/burst")
async def receive_burst(burst: Burst, background_tasks: BackgroundTasks):
    background_tasks.add_task(insert_pings_background, burst.pings)
    
    if burst.pings:
        latest_ping = burst.pings[-1]
        eta = update_bus_registry(latest_ping) # Changed from update_bus_state_and_predict
        msg = {
            "type": "update",
            "bus_id": latest_ping.bus_id,
            "lat": latest_ping.lat,
            "lon": latest_ping.lon,
            "speed": latest_ping.speed,
            "heading": latest_ping.heading,
            "timestamp": latest_ping.timestamp,
            "mode": latest_ping.mode,
            "eta": eta
        }
        await manager.broadcast(msg)
        
    return {"status": "ok", "suggested_mode": current_sim_mode}

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)
