// Initialize Map centered near new requested college location
const map = L.map('map', {
    zoomControl: false
}).setView([11.065559, 77.092714], 12);

L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', {
    maxZoom: 19,
    attribution: '© OpenStreetMap contributors, © CartoDB'
}).addTo(map);

// Route color palette — one distinct color per destination
const ROUTE_COLORS = {
    'bus_Gandhipuram':  '#ff6b6b', // Coral red
    'bus_Tiruppur':     '#ffd93d', // Yellow
    'bus_Pollachi':     '#6bcb77', // Green
    'bus_Annur':        '#4d96ff', // Blue
    'bus_Singanallur':  '#c77dff'  // Purple
};

// Route polylines drawn from routes.json
const routeLines = {};

function makeColoredBusIcon(color) {
    return L.divIcon({
        html: `<div style="font-size:22px;filter:drop-shadow(0 0 6px ${color});">🚌</div>`,
        className: 'bus-icon',
        iconSize: [28, 28],
        iconAnchor: [14, 14]
    });
}

// State
const buses = {}; // { bus_id: { marker, lat, lon, speed, heading, last_update_ts, mode, eta } }
let currentSystemMode = 'A'; // A, B, C
let activeRoute = 'all';

// Load geometric routes and draw colored polylines (Google Maps style)
fetch('http://localhost:8000/routes')
    .then(r => r.json())
    .then(data => {
        for (const [busId, coords] of Object.entries(data)) {
            if (!coords || coords.length === 0) continue;
            const color = ROUTE_COLORS[busId] || '#ffffff';

            // Outer glow layer
            L.polyline(coords, {
                color: color, weight: 14, opacity: 0.15,
                smoothFactor: 1, interactive: false
            }).addTo(map);

            // Main solid route line
            const line = L.polyline(coords, {
                color: color, weight: 5, opacity: 0.92,
                smoothFactor: 1, lineCap: 'round', lineJoin: 'round',
                interactive: false
            }).addTo(map);

            routeLines[busId] = line;
        }
    })
    .catch(err => console.warn('Could not load routes from backend:', err));

// Stop markers — { busId: [ L.circleMarker, ... ] }
const stopMarkers = {};
// Raw stop data  — { busId: [ [lat, lon, name], ... ] }
const busStopsData = {};

// Load and draw named stop markers
fetch('http://localhost:8000/stops')
    .then(r => r.json())
    .then(data => {
        for (const [busId, stops] of Object.entries(data)) {
            const color = ROUTE_COLORS[busId] || '#ffffff';
            stopMarkers[busId] = [];
            busStopsData[busId] = stops;   // store raw coords + name

            stops.forEach(([lat, lon, name], idx) => {
                const marker = L.circleMarker([lat, lon], {
                    radius: 7,
                    color: color,
                    weight: 3,
                    fillColor: '#ffffff',
                    fillOpacity: 1
                }).addTo(map);

                marker.bindPopup(`
                    <div style="font-family:Inter,sans-serif;min-width:160px">
                        <div style="font-size:11px;color:#64748b;text-transform:uppercase;letter-spacing:1px">Stop ${idx + 1}</div>
                        <div style="font-size:15px;font-weight:700;margin-top:4px">${name}</div>
                        <div style="font-size:12px;color:#94a3b8;margin-top:2px">${busId.replace('bus_', '')} Route</div>
                    </div>
                `, { maxWidth: 220 });

                stopMarkers[busId].push(marker);
            });
        }
    })
    .catch(err => console.warn('Could not load stops from backend:', err));

// ── Snap coordinate to the nearest point on a polyline ──
function getNearestPointOnLine(pt, poly) {
    let nearest = null;
    let minDist = Infinity;
    const latlngs = poly.getLatLngs();
    
    for (let i = 0; i < latlngs.length - 1; i++) {
        const p1 = latlngs[i];
        const p2 = latlngs[i+1];
        const closest = L.LineUtil.closestPointOnSegment(map.latLngToLayerPoint(pt), map.latLngToLayerPoint(p1), map.latLngToLayerPoint(p2));
        const closestLatLng = map.layerPointToLatLng(closest);
        const d = pt.distanceTo(closestLatLng);
        if (d < minDist) {
            minDist = d;
            nearest = closestLatLng;
        }
    }
    return nearest;
}

function snapToBusRoute(busId, lat, lon) {
    const poly = routeLines[busId];
    if (!poly) return { lat, lon };
    const snapped = getNearestPointOnLine(L.latLng(lat, lon), poly);
    return snapped ? { lat: snapped.lat, lon: snapped.lng } : { lat, lon };
}

// ── Haversine distance between two lat/lon points (in meters) ──
function haversine(lat1, lon1, lat2, lon2) {
    const R = 6371000; // Earth radius in meters
    const toRad = (deg) => deg * Math.PI / 180;
    const dLat = toRad(lat2 - lat1);
    const dLon = toRad(lon2 - lon1);
    const a = Math.sin(dLat / 2) ** 2 +
              Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) ** 2;
    return R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

// ── Get progress along a polyline (0.0 = start, 1.0 = end) ──
function getProgressAlongRoute(lat, lon, polyline) {
    if (!polyline) return -1;
    const latlngs = polyline.getLatLngs();
    if (latlngs.length < 2) return -1;

    let totalLen = 0;
    const segLens = [];
    for (let i = 0; i < latlngs.length - 1; i++) {
        const d = haversine(latlngs[i].lat, latlngs[i].lng, latlngs[i+1].lat, latlngs[i+1].lng);
        segLens.push(d);
        totalLen += d;
    }
    if (totalLen === 0) return 0;

    // Find the closest segment and project the point onto it
    let bestDist = Infinity;
    let bestProgress = 0;
    let cumLen = 0;
    for (let i = 0; i < segLens.length; i++) {
        const A = latlngs[i], B = latlngs[i+1];
        // Closest point on segment AB to point P
        const pt = map.latLngToLayerPoint(L.latLng(lat, lon));
        const a = map.latLngToLayerPoint(A);
        const b = map.latLngToLayerPoint(B);
        const closest = L.LineUtil.closestPointOnSegment(pt, a, b);
        const closestLL = map.layerPointToLatLng(closest);
        const d = haversine(lat, lon, closestLL.lat, closestLL.lng);
        if (d < bestDist) {
            bestDist = d;
            // How far along this segment is the projection?
            const segFrac = haversine(A.lat, A.lng, closestLL.lat, closestLL.lng) / Math.max(segLens[i], 1);
            bestProgress = (cumLen + segFrac * segLens[i]) / totalLen;
        }
        cumLen += segLens[i];
    }
    return bestProgress;
}

// ── Compute ETAs to each stop for a given bus ──
function computeStopETAs(bus) {
    const stops = busStopsData[bus.id];
    if (!stops || stops.length === 0) return [];

    const speedMs = Math.max(bus.speed, 1);
    const poly = routeLines[bus.id];

    // Get bus progress along its route (0 to 1)
    const busProgress = getProgressAlongRoute(bus.lat, bus.lon, poly);

    // Calculate each stop's progress along the route + distance from bus
    const stopDetails = stops.map(([slat, slon, name]) => {
        const distM = haversine(bus.lat, bus.lon, slat, slon);
        const stopProgress = getProgressAlongRoute(slat, slon, poly);
        return { name, slat, slon, distM, stopProgress };
    });

    return stopDetails.map((s, i) => {
        const distKm  = (s.distM / 1000).toFixed(1);
        let etaSec  = s.distM / speedMs;
        
        // Base inflation factor for all modes (simulation speeds can result in very small ETAs)
        etaSec = etaSec * 3.0; 
        
        // Slightly inflate padding for AI mode 
        if (bus.mode === 'C' || bus.mode === 'C_PRED') {
            etaSec = etaSec * 1.35; // 35% time buffer
        }
        
        const arrTime = new Date(Date.now() + etaSec * 1000);
        const hhmm    = arrTime.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', hour12: true });
        
        // A stop is "passed" if the bus's route progress is beyond this stop's route progress
        let status = 'upcoming';
        if (busProgress >= 0 && s.stopProgress >= 0) {
            if (s.stopProgress < busProgress - 0.01) {
                status = 'passed';
            } else if (s.distM < 300) {
                status = 'current';
            }
        }

        return { 
            name: s.name, 
            distKm, 
            etaSec, 
            hhmm, 
            status 
        };
    });
}
// UI Elements
const healthText = document.getElementById('health-text');
const healthDot = document.getElementById('health-dot');
const healthBar = document.getElementById('health-bar');
const busListEl = document.getElementById('bus-list');
const routeBtns = document.querySelectorAll('.route-btn');

routeBtns.forEach(btn => {
    btn.addEventListener('click', () => {
        routeBtns.forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        activeRoute = btn.dataset.route;
        updateDashboardUI();
    });
});



// Dead Reckoning & Interpolation Loop (runs every 100ms)
setInterval(() => {
    const now = Date.now() / 1000;
    
    for (const [id, bus] of Object.entries(buses)) {
        const isGhost = (bus.mode === 'B' || bus.mode === 'C' || bus.mode === 'C_PRED');
        const timeSinceLastUpdate = now - bus.last_update_ts;

        // ── Predictive Smoothing (Interpolation) ──
        // Move towards target over 2 seconds
        if (bus.targetLat && bus.targetLon) {
            const lerpFactor = 0.1; // Smoothly approach target
            const dLat = (bus.targetLat - bus.lat) * lerpFactor;
            const dLon = (bus.targetLon - bus.lon) * lerpFactor;
            
            // If we're very close, just snap
            if (Math.abs(dLat) < 0.000001 && Math.abs(dLon) < 0.000001) {
                bus.lat = bus.targetLat;
                bus.lon = bus.targetLon;
                bus.targetLat = null;
                bus.targetLon = null;
            } else {
                bus.lat += dLat;
                bus.lon += dLon;
            }
            bus.marker.setLatLng([bus.lat, bus.lon]);
        } 
        // ── Dead Reckoning (If no target or target reached but still waiting for data) ──
        else if (isGhost && timeSinceLastUpdate > 1.0) {
            const distMeters = bus.speed * 0.1; 
            const headingRad = (90 - bus.heading) * (Math.PI / 180);
            
            const dLat = (distMeters * Math.sin(headingRad)) / 111111;
            const dLon = (distMeters * Math.cos(headingRad)) / (111111 * Math.cos(bus.lat * Math.PI / 180));
            
            bus.lat += dLat;
            bus.lon += dLon;
            bus.marker.setLatLng([bus.lat, bus.lon]);
        }
    }
    // Update UI every 100ms for smooth ETA and Distance numbers
    updateDashboardUI();
}, 100);

function updateDashboardUI() {
    busListEl.innerHTML = '';
    
    // Update route line opacities
    for (const [busId, line] of Object.entries(routeLines)) {
        if (activeRoute === 'all') {
            line.setStyle({ opacity: 0.75, weight: 4 });
        } else if (activeRoute === busId) {
            line.setStyle({ opacity: 1.0, weight: 6 });
        } else {
            line.setStyle({ opacity: 0.3, weight: 2 }); // Less dramatic fade
        }
    }

    // Update stop marker visibility in sync with route filtering
    for (const [busId, markers] of Object.entries(stopMarkers)) {
        const visible = (activeRoute === 'all' || activeRoute === busId);
        markers.forEach(m => {
            m.setStyle({ fillOpacity: visible ? 1 : 0.08, opacity: visible ? 1 : 0.08 });
        });
    }
    
    // Sort buses by ID
    const sortedBuses = Object.values(buses).sort((a, b) => a.id.localeCompare(b.id)); 
    
    for (const bus of sortedBuses) {
        const isFocused = (activeRoute !== 'all' && activeRoute === bus.id);
        
        // Dim unselected buses slightly instead of stopping/hiding them
        const iconEl = bus.marker.getElement();
        if (iconEl) {
            if (activeRoute !== 'all' && !isFocused) {
                iconEl.style.opacity = '0.5';
                iconEl.style.filter = 'grayscale(50%)';
            } else {
                iconEl.style.opacity = '1';
                iconEl.style.filter = 'none';
                if (bus.mode === 'C' || bus.mode === 'B' || bus.mode === 'C_PRED') {
                    iconEl.classList.add('ghost-mode');
                } else {
                    iconEl.classList.remove('ghost-mode');
                }
            }
        }
        
        const color = ROUTE_COLORS[bus.id] || '#3b82f6';
        const speedKph = Math.round(bus.speed * 3.6);

        if (activeRoute !== 'all' && !isFocused) {
            continue; // Hide other buses from the list when one is focused
        }

        if (isFocused) {
            const stopETAs = computeStopETAs(bus);
            const isBlackout = (bus.mode === 'C' || bus.mode === 'C_PRED');
            const statusLine = isBlackout
                ? '<span style="color:#ef4444">⚠ Blackout — AI Predicting</span>'
                : `<span style="color:#94a3b8">Speed: <b style="color:white">${speedKph} km/h</b></span>`;

            const li = document.createElement('li');
            li.className = 'bus-item bus-focused active'; // Add active class for styling
            li.innerHTML = `
                <div class="bus-focused-header">
                    <span class="bus-id" style="color:${color}">${bus.id.replace('bus_','')}</span>
                    ${statusLine}
                </div>
                <div class="stop-eta-list-header">
                    <span>Stop</span>
                    <span>Dist.</span>
                    <span>ETA ${isBlackout ? '(AI)' : ''}</span>
                </div>
                <ul class="stop-eta-list">
                    ${stopETAs.map((s, i) => {
                        const isPassed = s.status === 'passed';
                        const dotColor = isPassed ? '#475569' : color;
                        const opacity = isPassed ? '0.4' : '1';
                        const displayTime = isPassed ? '✓' : (isBlackout ? 'Est. ' + s.hhmm : s.hhmm);
                        
                        return `
                        <li class="stop-eta-item" style="opacity: ${opacity}">
                            <div class="stop-name-group">
                                <span class="stop-dot-small" style="background:${dotColor}"></span>
                                <span class="stop-name" style="${isPassed ? 'text-decoration: line-through' : ''}">${s.name}</span>
                            </div>
                            <span class="stop-dist">${isPassed ? 'Passed' : s.distKm + ' km'}</span>
                            <span class="stop-time" style="${isBlackout ? 'background:rgba(239,68,68,0.15); color:#f87171' : ''}">${displayTime}</span>
                        </li>
                        `;
                    }).join('')}
                </ul>
            `;
            busListEl.appendChild(li);

            // Camera focus: use flyTo for smoother transition
            map.panTo([bus.lat, bus.lon], { animate: true, duration: 0.5 });

        } else {
            // Summary view for all other buses (they stay in the list!)
            const li = document.createElement('li');
            li.className = 'bus-item';
            const isBlackout = (bus.mode === 'C' || bus.mode === 'C_PRED');
            li.innerHTML = `
                <div class="bus-meta">
                    <span class="bus-id">${bus.id}</span>
                    <span class="bus-eta" style="${isBlackout ? 'color:#f87171' : ''}">${isBlackout ? 'AI Predicted' : 'Select for Schedule'}</span>
                </div>
                <span class="speed-badge">${speedKph} km/h</span>
            `;
            // Clicking a list item also selects that route
            li.onclick = () => {
                activeRoute = bus.id;
                routeBtns.forEach(b => {
                    b.classList.remove('active');
                    if(b.dataset.route === bus.id) b.classList.add('active');
                });
                updateDashboardUI();
            };
            busListEl.appendChild(li);
        }
    }
}

function updateSystemStatus(mode) {
    if (currentSystemMode === mode) {
        // Sync active button class even if mode hasn't changed (first load)
        const modeBtns = document.querySelectorAll('.mode-btn');
        modeBtns.forEach(b => {
            b.classList.toggle('active', b.dataset.mode === mode);
        });
        return;
    }
    
    currentSystemMode = mode;
    
    healthDot.classList.remove('green', 'yellow', 'red');
    healthBar.classList.remove('green-bar', 'yellow-bar', 'red-bar');
    
    // Sync buttons
    const modeBtns = document.querySelectorAll('.mode-btn');
    modeBtns.forEach(b => {
        b.classList.toggle('active', b.dataset.mode === mode);
    });

    if (mode === 'A') {
        healthDot.classList.add('green');
        healthBar.classList.add('green-bar');
        healthText.innerText = "Online - Live GPS";
    } else if (mode === 'B') {
        healthDot.classList.add('yellow');
        healthBar.classList.add('yellow-bar');
        healthText.innerText = "Mode B: Sparse (10% GPS)";
    } else if (mode === 'C' || mode === 'C_PRED') {
        healthDot.classList.add('red');
        healthBar.classList.add('red-bar');
        healthText.innerText = "Offline - AI Tracking";
    }
}

// WebSocket Connection
const ws = new WebSocket('ws://localhost:8000/ws');

ws.onopen = () => {
    console.log("Connected to ResilientPath Intelligence Layer");
};

ws.onmessage = (event) => {
    const data = JSON.parse(event.data);
    
    if (data.type === 'update') {
        let { bus_id, lat, lon, speed, heading, timestamp, mode, eta } = data;
        
        // Level 2 LITE mode decompression (handled by websocket sending raw strings if I update it)
        // For now, pings are JSON. Let's apply Road Snapping.
        const snapped = snapToBusRoute(bus_id, lat, lon);
        lat = snapped.lat;
        lon = snapped.lon;

        updateSystemStatus(mode);
        const now = Date.now() / 1000;
        
        if (!buses[bus_id]) {
            const color = ROUTE_COLORS[bus_id] || '#ffffff';
            const icon = makeColoredBusIcon(color);
            buses[bus_id] = {
                id: bus_id,
                marker: L.marker([lat, lon], { icon }).addTo(map),
                lat, lon, speed, heading,
                targetLat: null, targetLon: null,
                last_update_ts: now,
                mode, eta
            };
        } else {
            const bus = buses[bus_id];
            
            // Set Target for interpolation instead of snapping
            bus.targetLat = lat;
            bus.targetLon = lon;
            
            bus.speed = speed;
            bus.heading = heading;
            bus.mode = mode;
            bus.eta = eta;
            bus.last_update_ts = now;
        }
    }
};

ws.onclose = () => {
    console.log("Disconnected from Intelligence Layer");
    healthText.innerText = "SERVER DOWN";
    healthDot.className = 'dot red';
    healthBar.className = 'progress-bar red-bar';
};
