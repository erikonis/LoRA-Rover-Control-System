// =============================================
// GLOBAL VARIABLES
// =============================================
let currentTab = 'home';
let device, server, service, writeChar, notifyChar;


// =============================================
// UI & LOGGING
// =============================================
function log(msg) {
    const isErr = msg.startsWith('Error') || msg.toLowerCase().includes('error') || msg.startsWith('Flash error');
    if (isErr) console.error('[mesh]', msg);
    else       console.log('[mesh]', msg);

    // Update status dot text for connection events
    const status = document.getElementById('connStatus');
    if (status && (msg.includes('Connected') || msg.includes('disconnected') || msg.includes('Error') || msg.startsWith('Flash'))) {
        status.innerText = msg;
    }

    // Append to monitor box
    const box = document.getElementById('monitorBox');
    if (box) appendMonitorLine(box, msg, isErr ? ' monitor-err' : '', 200);
}

function appendMonitorLine(box, msg, extraClass = '', maxLines = 200) {
    if (!box) return;
    const empty = box.querySelector('.monitor-empty');
    if (empty) empty.remove();
    const time = new Date().toLocaleTimeString('en-US', { hour12: false });
    const line = document.createElement('div');
    line.className = 'monitor-line' + extraClass;
    line.textContent = `[${time}] ${msg}`;
    box.appendChild(line);
    box.scrollTop = box.scrollHeight;
    while (box.children.length > maxLines) box.removeChild(box.firstChild);
}

function ensureMonitorPlaceholder(box, text) {
    if (!box) return;
    const hasRealLines = [...box.children].some(child => !child.classList.contains('monitor-empty'));
    if (hasRealLines || box.querySelector('.monitor-empty')) return;
    const line = document.createElement('div');
    line.className = 'monitor-line monitor-empty';
    line.textContent = text;
    box.appendChild(line);
}

function setTab(id) {
    currentTab = id;
    document.querySelectorAll('.view-section').forEach(v => v.classList.remove('active'));
    document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));

    const targetView = document.getElementById('view-' + id);
    if (targetView) targetView.classList.add('active');

    const btn = document.querySelector(`button[onclick="setTab('${id}')"]`);
    if (btn) btn.classList.add('active');

    if (id === 'mesh') setTimeout(() => meshResize({ recenter: true, heat: false }), 50);
    if (id === 'control') setTimeout(() => { updateControlMap(); updateControlDstSelect(); }, 100);
}

// =============================================
// BLUETOOTH CORE
// =============================================

// Reconnect / keepalive state
let _gattUUIDs         = null;
let _userDisconnected  = false;
let _reconnectTimer    = null;
let _reconnectAttempts = 0;
let _keepaliveTimer    = null;
const _RECONNECT_DELAYS = [1000, 2000, 5000, 10000, 15000]; // ms, last repeated

async function _setupGatt() {
    server  = await device.gatt.connect();
    service = await server.getPrimaryService(_gattUUIDs.svc);
    writeChar  = await service.getCharacteristic(_gattUUIDs.write);
    notifyChar = await service.getCharacteristic(_gattUUIDs.notify);
    await notifyChar.startNotifications();
    notifyChar.addEventListener('characteristicvaluechanged', handleControlData);
}

function _setConnectedUI(state) {
    // state: 'ok' | 'warn' | 'off'
    const dot    = document.getElementById('statusDot');
    const status = document.getElementById('connStatus');
    const conBtn = document.getElementById('conBtn');
    const disBtn = document.getElementById('disBtn');
    if (state === 'ok') {
        dot.className = 'dot ok'; status.innerText = 'connected';
        conBtn.disabled = true;  disBtn.disabled = false;
    } else if (state === 'warn') {
        dot.className = 'dot warn'; status.innerText = `reconnecting… (${_reconnectAttempts})`;
        conBtn.disabled = true;  disBtn.disabled = false;
    } else {
        dot.className = 'dot'; status.innerText = 'disconnected';
        conBtn.disabled = false; disBtn.disabled = true;
    }
}

function _startKeepalive() {
    _stopKeepalive();
    // Send a null byte every 15s — nRF strips it (replace '\x00',''), cmd check skips empty string.
    // Prevents browser GATT idle-disconnect.
    _keepaliveTimer = setInterval(async () => {
        if (!writeChar) return;
        try {
            const b = new Uint8Array([0]);
            if (writeChar.properties.writeWithoutResponse) await writeChar.writeValueWithoutResponse(b);
            else await writeChar.writeValue(b);
        } catch (_) { /* disconnect event fires separately */ }
    }, 15000);
}

function _stopKeepalive() {
    if (_keepaliveTimer) { clearInterval(_keepaliveTimer); _keepaliveTimer = null; }
}

async function _attemptReconnect() {
    if (!device || _userDisconnected) return;
    _reconnectAttempts++;
    const delay = _RECONNECT_DELAYS[Math.min(_reconnectAttempts - 1, _RECONNECT_DELAYS.length - 1)];
    log(`reconnect attempt ${_reconnectAttempts}…`);
    _setConnectedUI('warn');
    try {
        await _setupGatt();
        _reconnectAttempts = 0;
        _setConnectedUI('ok');
        _startKeepalive();
        log('✓ Reconnected');
    } catch (e) {
        log(`reconnect failed: ${e.message} — retry in ${delay / 1000}s`);
        _reconnectTimer = setTimeout(_attemptReconnect, delay);
    }
}

async function connect() {
    try {
        const gidVal = document.getElementById('gid').value;
        const gid    = parseInt(gidVal);
        const hex    = gid.toString(16).padStart(2, '0');
        const base   = `13172b58-${hex}`;

        const freq  = 900 + (gid - 1);
        const badge = document.querySelector('.badge');
        if (badge) badge.innerText = `${freq} MHz`;

        _gattUUIDs = {
            svc:    `${base}40-4150-b42d-22f30b0a0499`,
            write:  `${base}41-4150-b42d-22f30b0a0499`,
            notify: `${base}42-4150-b42d-22f30b0a0499`,
        };
        _userDisconnected = false;
        _reconnectAttempts = 0;

        log(`Connecting Group ${gid}…`);

        device = await navigator.bluetooth.requestDevice({
            filters:          [{ name: `MESH_G${gid}` }],
            optionalServices: [_gattUUIDs.svc],
        });
        device.addEventListener('gattserverdisconnected', onDisconnect);

        await _setupGatt();
        _setConnectedUI('ok');
        _startKeepalive();

        // Initialise mesh topology — use sentinel id=0 until MESH_INFO gives real NODE_ID
        meshMyId = 0;
        meshNodes.clear();
        meshLinks.clear();
        meshParticles.length = 0;
        meshMsgCount = 0;
        document.getElementById('meshMsgCount').innerText  = '0';
        document.getElementById('meshNodeCount').innerText = '0';
        document.getElementById('meshMyNodeId').innerText  = '…';

        const svg = document.getElementById('meshSvg');
        const w = svg ? svg.clientWidth  : 600;
        const h = svg ? svg.clientHeight : 400;
        meshNodes.set(0, {
            id: 0, hops: 0, rssi: 0, snr: 0, msgCount: 0, role: '?', stale: false,
            x: w / 2, y: h / 2, fx: w / 2, fy: h / 2,
            vx: 0, vy: 0, lastSeen: Date.now()
        });
        meshD3Update();

        log('✓ Connected!');
    } catch (e) {
        log('Error: ' + e);
    }
}

function disconnect() {
    _userDisconnected = true;
    _stopKeepalive();
    if (_reconnectTimer) { clearTimeout(_reconnectTimer); _reconnectTimer = null; }
    if (device && device.gatt.connected) device.gatt.disconnect();
}

function onDisconnect() {
    _stopKeepalive();
    writeChar = null; notifyChar = null;
    if (_userDisconnected) {
        _setConnectedUI('off');
        log('disconnected');
    } else {
        log('connection lost — auto-reconnecting…');
        _reconnectTimer = setTimeout(_attemptReconnect, _RECONNECT_DELAYS[0]);
    }
}

async function send(cmd) {
    if (!writeChar) return;
    const data = new TextEncoder().encode(cmd);
    try {
        if (writeChar.properties.writeWithoutResponse) await writeChar.writeValueWithoutResponse(data);
        else await writeChar.writeValue(data);
    } catch (e) { log('Tx Error: ' + e); }
}

async function transportSend(cmd) {
    if (writeChar) {
        await send(cmd);
        return true;
    }
    log('No active BLE or serial transport.');
    return false;
}


function handleControlData(e) {
    const msg = new TextDecoder().decode(e.target.value);
    if (!msg || msg.length === 0) return;

    if (msg.startsWith("MESH_RX:"))     { handleMeshRx(msg.substring(8)); return; }
    if (msg.startsWith("MESH_TX:"))     { handleMeshTx(msg.substring(8)); return; }
    if (msg.startsWith("MESH_INFO:"))   { handleMeshInfo(msg.substring(10)); return; }
    if (msg.startsWith("MESH_ROUTE:"))  { handleMeshRoute(msg.substring(11)); return; }
    if (msg.startsWith("MESH_NB:"))     { handleMeshNeighbor(msg.substring(8)); return; }
    if (msg.startsWith("MESH_PING:"))   { /* heartbeat — silent */ return; }
    if (msg.startsWith("MESH_ERR:"))    { log("node_error: " + msg.substring(9)); return; }
    if (msg.startsWith("MESH_DROP:"))   { log("node_drop: " + msg.substring(10)); return; }
    if (msg.startsWith("MESH_TOPOLOGY:")) { handleMeshTopology(msg.substring(13)); return; }
    if (msg.startsWith("MESH_NODE_ADD:")) { handleMeshNodeAdd(parseInt(msg.substring(14))); return; }
    if (msg.startsWith("MESH_NODE_REMOVE:")) { handleMeshNodeRemove(parseInt(msg.substring(17))); return; }
    if (msg.startsWith("MESH_SF:"))         { updateSfDisplay(parseInt(msg.substring(8))); return; }

    log("rx: " + msg);
}

// ── Topology graph handlers ─────────────────────────────────────────────────

function handleMeshTopology(data) {
    const now = Date.now();
    meshGraph.clear();
    if (data === 'none') {
        meshD3Update();
        addMeshLog('topology: 0 edges', 'rt');
        return;
    }
    const edges = data.split(';').filter(Boolean);
    for (const edge of edges) {
        const parts = edge.split(',').map(Number);
        const a = parts[0], b = parts[1], rssi = parts[2], snr = parts[3] ?? null;
        if (!meshGraph.has(a)) meshGraph.set(a, new Map());
        if (!meshGraph.has(b)) meshGraph.set(b, new Map());
        meshGraph.get(a).set(b, { rssi, snr, lastActive: now });
        meshGraph.get(b).set(a, { rssi, snr, lastActive: now });
    }
    // Ensure all nodes referenced in graph exist in meshNodes and stay fresh
    for (const [nid, neighbors] of meshGraph) {
        if (!meshNodes.has(nid)) {
            meshAddOrUpdate(nid, 1, 0, null);
        } else {
            meshNodes.get(nid).lastSeen = now;
            meshNodes.get(nid).stale = false;
        }
        for (const nbrId of neighbors.keys()) {
            if (!meshNodes.has(nbrId)) {
                meshAddOrUpdate(nbrId, 1, 0, null);
            } else {
                meshNodes.get(nbrId).lastSeen = now;
                meshNodes.get(nbrId).stale = false;
            }
        }
    }
    meshD3Update();
    addMeshLog(`topology: ${edges.length} edges`, 'rt');
}

function handleMeshNodeAdd(nodeId) {
    log(`topology: new node N${nodeId}`);
    if (!meshNodes.has(nodeId)) meshAddOrUpdate(nodeId, 1, 0, null);
    else { meshNodes.get(nodeId).lastSeen = Date.now(); meshNodes.get(nodeId).stale = false; }
    meshD3Update();
}

function handleMeshNodeRemove(nodeId) {
    log(`topology: node N${nodeId} removed`);
    meshGraph.delete(nodeId);
    for (const [nid, neighbors] of meshGraph) {
        neighbors.delete(nodeId);
    }
    // Don't remove from meshNodes — let stale detection handle it
    meshD3Update();
}

function handleMeshRoute(data) {
    // dest|next_hop|hops
    const [dest, nh, hops] = data.split('|');
    const destId  = parseInt(dest);
    const nhId    = parseInt(nh);
    const hopsNum = parseInt(hops);
    addMeshLog(`route N${dest}: next=N${nh} hops=${hops}`, 'rt');

    const svgEl = document.getElementById('meshSvg');
    const cx = svgEl ? (svgEl.clientWidth  || 600) / 2 : 300;
    const cy = svgEl ? (svgEl.clientHeight || 400) / 2 : 200;

    // Ensure dest node exists at correct hop distance
    if (!meshNodes.has(destId)) {
        const angle = Math.random() * Math.PI * 2;
        const dist  = 100 + hopsNum * 80 + Math.random() * 30;
        meshNodes.set(destId, {
            id: destId, hops: hopsNum, rssi: 0, snr: 0, msgCount: 0, stale: false,
            x: cx + Math.cos(angle) * dist, y: cy + Math.sin(angle) * dist,
            vx: 0, vy: 0, lastSeen: Date.now()
        });
    } else {
        const n = meshNodes.get(destId);
        n.hops = hopsNum;
        n.lastSeen = Date.now();
        n.stale = false;
        n.gone = false;
    }

    // Ensure relay (nh) node exists if not gateway
    if (nhId !== meshMyId) {
        if (!meshNodes.has(nhId)) {
            const angle = Math.random() * Math.PI * 2;
            const dist  = 100 + (hopsNum - 1) * 80 + Math.random() * 30;
            meshNodes.set(nhId, {
                id: nhId, hops: hopsNum - 1, rssi: 0, snr: 0, msgCount: 0, stale: false,
                x: cx + Math.cos(angle) * dist, y: cy + Math.sin(angle) * dist,
                vx: 0, vy: 0, lastSeen: Date.now()
            });
        } else {
            const n = meshNodes.get(nhId);
            if (hopsNum - 1 < (n.hops || 99)) n.hops = hopsNum - 1;
            n.lastSeen = Date.now();
            n.stale = false;
            n.gone = false;
        }
    }

    // Direct route ads have dest == next_hop. Draw local <-> dest, never dest <-> dest.
    const linkAId = destId === nhId ? meshMyId : destId;
    const linkBId = destId === nhId ? destId : nhId;
    const lkA = Math.min(linkAId, linkBId), lkB = Math.max(linkAId, linkBId);
    const existing = meshLinks.get(`${lkA}-${lkB}`);
    meshLinks.set(`${lkA}-${lkB}`, {
        rssi: existing ? existing.rssi : 0,
        snr:  existing ? existing.snr  : null,
        sf:   existing ? existing.sf   : undefined,
        hops: 1,
        lastActive: Date.now()
    });

    updateMeshNodeList();
    updateMeshDstSelect();
    meshD3Update();
}

function handleMeshNeighbor(data) {
    // node|rssi|snr|role  (role optional for backward compat)
    const parts = data.split('|');
    const nodeId  = parseInt(parts[0]);
    const rssiVal = parseFloat(parts[1]);
    const snrVal  = parseFloat(parts[2]);
    const role    = parts[3] || null;

    // Ensure node exists (direct neighbor = 1 hop)
    const svgEl = document.getElementById('meshSvg');
    const cx = svgEl ? (svgEl.clientWidth  || 600) / 2 : 300;
    const cy = svgEl ? (svgEl.clientHeight || 400) / 2 : 200;
    if (!meshNodes.has(nodeId)) {
        const angle = Math.random() * Math.PI * 2;
        meshNodes.set(nodeId, {
            id: nodeId, hops: 1, rssi: rssiVal, snr: snrVal, msgCount: 0,
            role: role || '?', stale: false,
            x: cx + Math.cos(angle) * 140, y: cy + Math.sin(angle) * 140,
            vx: 0, vy: 0, lastSeen: Date.now(), _lastDirect: Date.now()
        });
        document.getElementById('meshNodeCount').innerText =
            [...meshNodes.keys()].filter(k => k !== meshMyId).length;
        updateMeshDstSelect();
    } else {
        const n = meshNodes.get(nodeId);
        n.rssi = rssiVal; n.snr = snrVal; n.lastSeen = Date.now(); n._lastDirect = Date.now();
        if (role) n.role = role;
    }

    // Always create/update the direct link
    const lkA = Math.min(nodeId, meshMyId), lkB = Math.max(nodeId, meshMyId);
    meshLinks.set(`${lkA}-${lkB}`, { rssi: rssiVal, snr: snrVal, hops: 0, lastActive: Date.now() });

    updateMeshNodeList();
    meshD3Update();
    addMeshLog(`neighbor N${nodeId}: rssi=${rssiVal} snr=${snrVal}`, 'rt');
}


// =============================================
// MESH NETWORK
// =============================================
const TTL_DEFAULT = 6;

let meshMyId      = 0;
let meshMsgCount  = 0;
const meshNodes     = new Map();
const meshLinks     = new Map();
const meshParticles = [];
const meshGraph     = new Map();  // Map<nodeId, Map<neighborId, {rssi, lastActive}>> — full topology

// D3 state
let meshSim          = null;
let meshSvgRoot      = null;
let meshZoomTransform = d3.zoomIdentity;
let selectedDst      = 0;
let _serialPort      = null;
let _serialWriter    = null;
let _particleId      = 0;
let _meshLayoutSignature = '';
let _meshLastSize = { w: 0, h: 0 };

// SF → link color (green=best, red=worst)
const STALE_TIMEOUT_MS = 12000;  // node considered stale after 12s no contact

// Combined link quality — lower score = worse link. Uses both RSSI and SNR.
// RSSI: 0 (≤-120) to 90 (>-30). SNR: 0 (≤-15) to 35 (>20).
// Returns 0–125 where higher = better link.
function linkScore(rssi, snr) {
    const r = Math.max(-120, Math.min(-30, Number(rssi || -80)));
    const s = Math.max(-15, Math.min(20, Number(snr || 0)));
    const rScore = (r + 120) * (90 / 90);       // 0..90
    const sScore = (s + 15) * (35 / 35);         // 0..35
    return rScore + sScore;
}
// Link color based on combined quality
function linkQualityColor(rssi, snr) {
    const s = linkScore(rssi, snr);
    if (s > 80) return '#1A7F37';   // green — strong
    if (s > 50) return '#D29922';   // yellow — medium
    return '#CF222E';                // red — weak
}
function roleColor(role) {
    switch (role) {
        case 'C': return '#0969DA';  // blue — controller
        case 'E': return '#CF222E';  // red — endpoint
        case 'R': return '#1A7F37';  // green — relay
        default:  return '#8C959F';  // gray — unknown
    }
}

function meshInit() {
    const svgEl = document.getElementById('meshSvg');
    if (!svgEl) return;

    const svg = d3.select('#meshSvg');
    const w   = svgEl.clientWidth  || 600;
    const h   = svgEl.clientHeight || 400;
    svg.attr('width', w).attr('height', h);

    // Grid dot pattern background
    const defs = svg.append('defs');
    const pattern = defs.append('pattern')
        .attr('id', 'grid-dots').attr('width', 24).attr('height', 24)
        .attr('patternUnits', 'userSpaceOnUse');
    pattern.append('circle').attr('cx', 2).attr('cy', 2).attr('r', 1)
        .attr('fill', '#D0D7DE');
    svg.append('rect').attr('width', '100%').attr('height', '100%')
        .attr('fill', 'url(#grid-dots)');

    // Zoom
    const zoom = d3.zoom().scaleExtent([0.2, 4])
        .on('zoom', e => {
            meshZoomTransform = e.transform;
            if (meshSvgRoot) meshSvgRoot.attr('transform', e.transform);
        });
    svg.call(zoom);

    // Root group — layers in Z order
    meshSvgRoot = svg.append('g');
    meshSvgRoot.append('g').attr('class', 'mesh-rings');
    meshSvgRoot.append('g').attr('class', 'mesh-links');
    meshSvgRoot.append('g').attr('class', 'mesh-particles');
    meshSvgRoot.append('g').attr('class', 'mesh-nodes');

    // Force simulation — link distance varies with RSSI (strong=close, weak=far)
    function linkDistance(rssi, snr) {
        // Combined quality → distance: strong=close, weak=far
        const s = linkScore(rssi, snr);
        if (s > 80)      return 130 - (s - 80) * 3.0;       // green → 40–130px
        else if (s > 50) return 200 - (s - 50) * (70/30);   // yellow → 130–200px
        else             return 280 - s * (80/50);           // red → 200–280px
    }
    meshSim = d3.forceSimulation()
        .force('link', d3.forceLink().id(d => d.id).distance(d => linkDistance(d.rssi, d.snr)).strength(0.6))
        .force('charge', d3.forceManyBody().strength(d => (d._hasActiveLinks || d.id === meshMyId) ? -150 : 0))
        .force('collision', d3.forceCollide(40))
        .alphaDecay(0.08)
        .on('tick', meshD3Tick);

    meshAnimLoop();
    setInterval(updateMeshNodeList, 2000);
}

function meshResize(options = {}) {
    const svgEl = document.getElementById('meshSvg');
    if (!svgEl) return;
    const recenter = !!options.recenter;
    const heat = !!options.heat;
    const w = svgEl.clientWidth  || 600;
    const h = svgEl.clientHeight || 400;
    const cx = w / 2, cy = h / 2;
    const oldCx = (_meshLastSize.w || w) / 2;
    const oldCy = (_meshLastSize.h || h) / 2;
    const dx = cx - oldCx;
    const dy = cy - oldCy;
    _meshLastSize = { w, h };

    d3.select('#meshSvg').attr('width', w).attr('height', h);

    if (meshSim) {
        if (recenter && (dx || dy)) {
            meshNodes.forEach(n => {
                n.x = (n.x || cx) + dx;
                n.y = (n.y || cy) + dy;
                if (n.fx != null) n.fx += dx;
                if (n.fy != null) n.fy += dy;
            });
        }
        const gw = meshNodes.get(meshMyId);
        if (gw) { gw.x = cx; gw.y = cy; gw.fx = cx; gw.fy = cy; gw.vx = 0; gw.vy = 0; }
        if (heat) meshSim.alpha(Math.max(meshSim.alpha(), 0.04)).restart();
        else meshD3Tick();
    }
}

function meshUpdateSelection() {
    if (!meshSvgRoot) return;
    meshSvgRoot.select('.mesh-nodes').selectAll('g.mesh-node')
        .select('path.selection-ring')
        .attr('opacity', d => d.id === selectedDst ? 1 : 0);
}

function meshLayoutSignature(activeNodes, linksArr) {
    const nodes = activeNodes.map(n => `${n.id}:${n.role || '?'}`).sort().join(',');
    const links = linksArr.map(d => {
        const s = typeof d.source === 'object' ? d.source.id : d.source;
        const t = typeof d.target === 'object' ? d.target.id : d.target;
        return `${Math.min(s, t)}-${Math.max(s, t)}`;
    }).sort().join(',');
    return `${nodes}|${links}`;
}

function meshD3Update() {
    if (!meshSvgRoot || !meshSim) return;

    const svgEl = document.getElementById('meshSvg');
    const w  = svgEl ? (svgEl.clientWidth  || 600) : 600;
    const h  = svgEl ? (svgEl.clientHeight || 400) : 400;
    const cx = w / 2, cy = h / 2;

    const nodesArr = [...meshNodes.values()];

    // Ensure gateway starts pinned; meshResize owns later recentering.
    const gw = meshNodes.get(meshMyId);
    if (gw && gw.fx == null) { gw.x = cx; gw.y = cy; gw.fx = cx; gw.fy = cy; gw.vx = 0; gw.vy = 0; }

    // ── Link / node lifecycle timeouts ──────────────────────────────────────
    const LINK_FADE_START_MS = 12000;   // 12s:  link turns dashed
    const LINK_FADE_END_MS   = 30000;   // 30s:  link fully transparent, removed
    const NODE_FADE_START_MS = 30000;   // 30s:  node starts fading (after links gone)
    const NODE_FADE_END_MS   = 150000;  // 2.5m: node fully transparent, removed

    const nowTs = Date.now();
    const goneNodes = new Set();

    // First pass: basic age properties
    nodesArr.forEach(n => {
        if (n.id === meshMyId) {
            n.lastSeen = nowTs; n.stale = false; n.gone = false; n._fade = 0; n._hasLinks = true;
            return;
        }
        n._fade = 0; n._hasLinks = false;
    });

    // Build links — include fading links (within LINK_FADE_END_MS), skip fully expired
    const linkByKey = new Map();
    function addConnectionLink(aId, bId, info, sourceKind) {
        if (aId === bId) return;
        const linkAge = nowTs - info.lastActive;
        if (linkAge > LINK_FADE_END_MS) return;            // fully expired
        if (goneNodes.has(aId) || goneNodes.has(bId)) return;
        const key = `${Math.min(aId, bId)}-${Math.max(aId, bId)}`;
        const existing = linkByKey.get(key);
        if (existing && existing.lastActive >= info.lastActive) return;
        const linkSnr = info.snr != null ? info.snr
            : (meshNodes.get(aId)?.snr ?? meshNodes.get(bId)?.snr ?? null);
        // Effective age: max of link's own age and each endpoint node's age.
        // Prevents "ghost" links where a relay reports a node the controller
        // hasn't directly heard from in a while.
        const nodeA = meshNodes.get(aId);
        const nodeB = meshNodes.get(bId);
        // Use _lastDirect (real hello/data) for aging, not lastSeen (refreshed by route ads too)
        const nodeAAge = nodeA && nodeA.id !== meshMyId ? (nowTs - (nodeA._lastDirect || nodeA.lastSeen)) : 0;
        const nodeBAge = nodeB && nodeB.id !== meshMyId ? (nowTs - (nodeB._lastDirect || nodeB.lastSeen)) : 0;
        const effectiveAge = Math.max(linkAge, nodeAAge, nodeBAge);
        // Link fade: 0=solid, linear 0→1 from LINK_FADE_START_MS to LINK_FADE_END_MS
        const linkFade = Math.max(0, Math.min(1, (effectiveAge - LINK_FADE_START_MS) / (LINK_FADE_END_MS - LINK_FADE_START_MS)));
        linkByKey.set(key, {
            source: aId, target: bId,
            rssi: info.rssi, snr: linkSnr, sf: info.sf,
            hops: info.hops || 0, lastActive: info.lastActive,
            kind: sourceKind || 'connection',
            _fade: linkFade
        });
    }
    meshLinks.forEach((link, key) => {
        const [aId, bId] = key.split('-').map(Number);
        if (aId === bId) { meshLinks.delete(key); return; }
        addConnectionLink(aId, bId, link, 'route');
    });
    meshGraph.forEach((neighbors, srcId) => {
        neighbors.forEach((info, nbrId) => {
            addConnectionLink(srcId, nbrId, info, 'topology');
        });
    });
    const linksArr = [...linkByKey.values()];

    // Which nodes have at least one non-expired link (< LINK_FADE_END_MS)?
    const activeLinkNodes = new Set();
    linksArr.forEach(link => {
        const s = typeof link.source === 'object' ? link.source.id : link.source;
        const t = typeof link.target === 'object' ? link.target.id : link.target;
        activeLinkNodes.add(s); activeLinkNodes.add(t);
    });

    // Second pass: node fade, grey, freeze, unfreeze
    nodesArr.forEach(n => {
        if (n.id === meshMyId) return;
        const age = nowTs - n.lastSeen;
        n._hasLinks = activeLinkNodes.has(n.id);
        n.gone = age > NODE_FADE_END_MS;
        if (n.gone) { goneNodes.add(n.id); n._fade = 1; return; }
        // Node fade only after all links are gone: 0 at 30s, 1 at 2.5min
        n._fade = n._hasLinks ? 0 : Math.max(0, Math.min(1, (age - NODE_FADE_START_MS) / (NODE_FADE_END_MS - NODE_FADE_START_MS)));
        n.stale = n._hasLinks ? (age > STALE_TIMEOUT_MS) : true;
        // Freeze only nodes that PREVIOUSLY had links and lost them.
        // Brand-new nodes without links are not frozen — they stay where placed.
        if (!n._hasLinks && !n.gone && !n.pinned && n.fx == null && n._wasLinked) {
            const angle = Math.atan2(n.y - cy, n.x - cx) || Math.random() * Math.PI * 2;
            n.fx = cx + Math.cos(angle) * 310;
            n.fy = cy + Math.sin(angle) * 310;
        }
        if (n._hasLinks) { n._wasLinked = true; }
        // Unfreeze when links come back — node jumps back into simulation
        if (n._hasLinks && !n.pinned && n.fx != null) {
            n.fx = null; n.fy = null;
        }
    });
    // Mark for forces
    meshNodes.forEach(n => { n._hasActiveLinks = n._hasLinks || n.id === meshMyId; });

    // Subtle dashed hop-distance rings
    const ringsG = meshSvgRoot.select('.mesh-rings');
    const ringRadii = [120, 200, 280];
    const ringsSel = ringsG.selectAll('circle.orbit-ring').data(ringRadii);
    ringsSel.enter().append('circle').attr('class', 'orbit-ring')
        .merge(ringsSel)
        .attr('cx', cx).attr('cy', cy)
        .attr('r', d => d)
        .attr('fill', 'none')
        .attr('stroke', '#D0D7DE')
        .attr('stroke-width', 1)
        .attr('stroke-dasharray', '4,8');
    ringsSel.exit().remove();

    // Links
    const linksG  = meshSvgRoot.select('.mesh-links');
    // Key by ID — source/target are numbers when fresh, objects after D3 simulation resolves them
    const linkSel = linksG.selectAll('g.link-group').data(linksArr, d => {
        const s = typeof d.source === 'object' ? d.source.id : d.source;
        const t = typeof d.target === 'object' ? d.target.id : d.target;
        return `${s}-${t}`;
    });

    const linkEnter = linkSel.enter().append('g').attr('class', 'link-group mesh-link');
    linkEnter.append('line');
    linkEnter.append('text').attr('class', 'link-dbm')
        .attr('font-family', "'JetBrains Mono', monospace")
        .attr('font-size', '9px')
        .attr('text-anchor', 'middle')
        .attr('dominant-baseline', 'middle')
        .attr('paint-order', 'stroke')
        .attr('stroke', '#F6F9FC')
        .attr('stroke-width', 3)
        .attr('stroke-linejoin', 'round');
    linkEnter.append('text').attr('class', 'link-snr')
        .attr('font-family', "'JetBrains Mono', monospace")
        .attr('font-size', '9px')
        .attr('font-weight', '600')
        .attr('text-anchor', 'middle')
        .attr('dominant-baseline', 'middle')
        .attr('paint-order', 'stroke')
        .attr('stroke', '#F6F9FC')
        .attr('stroke-width', 3)
        .attr('stroke-linejoin', 'round');

    const linkMerge = linkEnter.merge(linkSel);
    // Line: solid when _fade=0, dashed + fading opacity as _fade→1
    linkMerge.select('line')
        .attr('stroke', d => d._fade > 0 ? '#D0D7DE' : linkQualityColor(d.rssi, d.snr))
        .attr('stroke-width', 2)
        .attr('stroke-opacity', d => Math.max(0, 0.7 * (1 - d._fade)))
        .attr('stroke-dasharray', d => d._fade > 0 ? '4,6' : null);
    // dBm label
    linkMerge.select('text.link-dbm')
        .attr('display', d => Number.isFinite(d.rssi) ? null : 'none')
        .attr('fill', d => {
            if (d._fade > 0) return '#D0D7DE';
            const c = linkQualityColor(d.rssi, d.snr);
            return c === '#1A7F37' ? '#0D4A1E' : c === '#D29922' ? '#8B5E00' : '#8B0000';
        })
        .attr('opacity', d => Math.max(0, 1 - d._fade))
        .text(d => {
            if (!Number.isFinite(d.rssi)) return '';
            return d._fade >= 1 ? '' : `${d.rssi}dBm`;
        });
    // SNR label
    linkMerge.select('text.link-snr')
        .attr('display', d => Number.isFinite(d.snr) ? null : 'none')
        .attr('fill', d => {
            if (d._fade > 0) return '#D0D7DE';
            if (d.snr == null) return 'transparent';
            const c = linkQualityColor(d.rssi, d.snr);
            return c === '#1A7F37' ? '#0D4A1E' : c === '#D29922' ? '#8B5E00' : '#8B0000';
        })
        .attr('opacity', d => Math.max(0, 1 - d._fade))
        .text(d => {
            if (!Number.isFinite(d.snr)) return '';
            return d._fade >= 1 ? '' : `SNR${Math.round(d.snr)}`;
        });

    linkSel.exit().remove();

    // Nodes — exclude gone nodes from SVG rendering
    const activeNodes = nodesArr.filter(n => !n.gone);
    const nodesG   = meshSvgRoot.select('.mesh-nodes');
    const nodeSel  = nodesG.selectAll('g.mesh-node').data(activeNodes, d => d.id);

    const nodeEnter = nodeSel.enter().append('g').attr('class', 'mesh-node');

    // Role-based shape path
    function shapePath(d, sz) {
        const s = sz || 20;
        switch (d.role) {
            case 'C': return `M0,${-s} L${s},0 L0,${s} L${-s},0 Z`;                // diamond
            case 'E': return `M${-s*0.85},${-s*0.85} L${s*0.85},${-s*0.85} L${s*0.85},${s*0.85} L${-s*0.85},${s*0.85} Z`;  // square
            case 'R': return `M0,${-s} L${s*0.87},${s*0.5} L${-s*0.87},${s*0.5} Z`; // triangle
            default:           return `M${-s},0 A${s},${s} 0 1,1 ${s},0 A${s},${s} 0 1,1 ${-s},0 Z`;  // circle
        }
    }
    function nodeSize(d) { return d.id === meshMyId ? 24 : 18; }

    nodeEnter.append('path').attr('class', 'node-shape');
    // Selection ring — larger accent outline
    nodeEnter.append('path').attr('class', 'selection-ring')
        .attr('fill', 'none')
        .attr('stroke', '#0969DA')
        .attr('stroke-width', 2);
    // Label
    nodeEnter.append('text').attr('class', 'node-label')
        .attr('font-family', "'JetBrains Mono', monospace")
        .attr('font-weight', '700')
        .attr('text-anchor', 'middle')
        .attr('dominant-baseline', 'middle');
    // Sublabel
    nodeEnter.append('text').attr('class', 'node-sublabel')
        .attr('font-family', "'JetBrains Mono', monospace")
        .attr('font-size', '9px')
        .attr('text-anchor', 'middle')
        .attr('dominant-baseline', 'middle')
        .attr('fill', '#8C959F');

    // Drag — gateway node is pinned, other nodes stay where the user places them.
    // Double-click a node to release its manual pin back to the live layout.
    const drag = d3.drag()
        .filter((event, d) => d.id !== meshMyId)
        .on('start', (event, d) => {
            if (!event.active) meshSim.alphaTarget(0.08).restart();
            d.fx = d.x; d.fy = d.y;
        })
        .on('drag', (event, d) => { d.fx = event.x; d.fy = event.y; })
        .on('end', (event, d) => {
            if (!event.active) meshSim.alphaTarget(0);
            d.fx = event.x; d.fy = event.y;
            d.pinned = true;
            d.vx = 0; d.vy = 0;
        });

    nodeEnter.call(drag);

    // Click to select destination
    nodeEnter.on('click', (event, d) => {
        if (d.id === meshMyId) return;
        selectedDst = (selectedDst === d.id) ? 0 : d.id;
        const sel = document.getElementById('meshDstSelect');
        if (sel) sel.value = String(selectedDst);
        meshUpdateSelection();
    });
    nodeEnter.on('dblclick', (event, d) => {
        if (d.id === meshMyId) return;
        event.stopPropagation();
        d.pinned = false;
        d.fx = null; d.fy = null;
        meshSim.alpha(Math.max(meshSim.alpha(), 0.08)).restart();
        meshD3Update();
    });

    const nodeMerge = nodeEnter.merge(nodeSel);

    // All nodes: role-colored fill, black edges. Gateway: thicker border.
    nodeMerge.select('path.node-shape')
        .attr('d', d => shapePath(d, nodeSize(d)))
        .attr('fill', d => (d._hasLinks || d.id === meshMyId) ? roleColor(d.role) : '#8C959F')
        .attr('stroke', '#1F2328')
        .attr('stroke-width', d => d.id === meshMyId ? 3 : 2)
        .attr('opacity', d => Math.max(0.08, 1 - d._fade));

    nodeMerge.select('path.selection-ring')
        .attr('d', d => shapePath(d, nodeSize(d) + 8))
        .attr('opacity', d => d.id === selectedDst ? 1 : 0);

    nodeMerge.select('text.node-label')
        .attr('font-size', d => d.id === meshMyId ? '12px' : '11px')
        .attr('fill', d => '#FFFFFF')
        .attr('opacity', d => Math.max(0.08, 1 - d._fade))
        .text(d => {
            if (d.id === 0) return '?';
            const roleTag = d.role && d.role !== '?' ? d.role : '';
            return `N${d.id}${roleTag}`;
        });

    nodeMerge.select('text.node-sublabel')
        .attr('dy', d => (nodeSize(d)) + 14)
        .attr('opacity', d => Math.max(0, 1 - d._fade))
        .text(d => {
            if (d.id === meshMyId) return d.role || 'gateway';
            if (!d._hasLinks && d._fade > 0) return d._fade >= 1 ? '' : 'lost';
            return d.hops > 0 ? `${d.hops}hop` : '';
        });

    nodeSel.exit().remove();

    // Update simulation — exclude gone nodes
    const signature = meshLayoutSignature(activeNodes, linksArr);
    const layoutChanged = signature !== _meshLayoutSignature;
    _meshLayoutSignature = signature;
    meshSim.nodes(activeNodes);
    meshSim.force('link').links(linksArr);
    if (layoutChanged) {
        meshSim.alpha(Math.max(meshSim.alpha(), 0.14)).restart();
    } else {
        // Data-only update (RSSI/SNR changed) — gentle nudge so link distances update
        meshSim.alpha(Math.max(meshSim.alpha(), 0.05)).restart();
    }
}

function meshD3Tick() {
    if (!meshSvgRoot) return;

    // Gateway is pinned by fx/fy. Avoid recalculating center on every tick;
    // panel resize handlers update it deliberately.
    if (meshMyId > 0) {
        const gw = meshNodes.get(meshMyId);
        if (gw && gw.fx != null) { gw.x = gw.fx; gw.y = gw.fy; gw.vx = 0; gw.vy = 0; }
    }

    // Update links
    meshSvgRoot.select('.mesh-links').selectAll('g.link-group').each(function(d) {
        const g    = d3.select(this);
        const src  = typeof d.source === 'object' ? d.source : meshNodes.get(d.source);
        const tgt  = typeof d.target === 'object' ? d.target : meshNodes.get(d.target);
        if (!src || !tgt) return;
        g.select('line')
            .attr('x1', src.x).attr('y1', src.y)
            .attr('x2', tgt.x).attr('y2', tgt.y);
        const mx = (src.x + tgt.x) / 2, my = (src.y + tgt.y) / 2;
        g.select('text.link-dbm')
            .attr('x', mx)
            .attr('y', my - 9);
        g.select('text.link-snr')
            .attr('x', mx)
            .attr('y', my + 9);
    });

    // Update nodes
    meshSvgRoot.select('.mesh-nodes').selectAll('g.mesh-node')
        .attr('transform', d => `translate(${d.x},${d.y})`);
}

function meshAnimLoop() {
    // Animate particles each rAF frame
    const particlesG = meshSvgRoot ? meshSvgRoot.select('.mesh-particles') : null;
    if (particlesG) {
        const now = Date.now();
        // Remove expired particles
        for (let i = meshParticles.length - 1; i >= 0; i--) {
            const p = meshParticles[i];
            const t = (now - p.born) / 700;
            if (t >= 1) meshParticles.splice(i, 1);
        }

        // Data join for SVG circles
        const circles = particlesG.selectAll('circle.mesh-pkt').data(meshParticles, d => d.id);

        circles.enter().append('circle')
            .attr('class', 'mesh-pkt')
            .attr('r', 5);

        particlesG.selectAll('circle.mesh-pkt').each(function(d) {
            const t       = (now - d.born) / 700;
            const srcNode = meshNodes.get(d.srcId);
            const dstNode = meshNodes.get(d.dstId);
            if (!srcNode || !dstNode) return;
            const x = srcNode.x + (dstNode.x - srcNode.x) * t;
            const y = srcNode.y + (dstNode.y - srcNode.y) * t;
            d3.select(this)
                .attr('cx', x).attr('cy', y)
                .attr('fill', d.color)
                .attr('opacity', 1 - t);
        });

        circles.exit().remove();
    }

    requestAnimationFrame(meshAnimLoop);
}

function meshAddOrUpdate(id, hops, rssi, snr, role) {
    const svgEl = document.getElementById('meshSvg');
    const cx    = svgEl ? (svgEl.clientWidth  || 600) / 2 : 300;
    const cy    = svgEl ? (svgEl.clientHeight || 400) / 2 : 200;

    if (!meshNodes.has(id)) {
        const angle = Math.random() * Math.PI * 2;
        const dist  = 100 + hops * 80 + Math.random() * 30;
        meshNodes.set(id, {
            id, hops, rssi, snr, msgCount: 1, role: role || '?', stale: false,
            x: cx + Math.cos(angle) * dist,
            y: cy + Math.sin(angle) * dist,
            vx: 0, vy: 0, lastSeen: Date.now(), _lastDirect: Date.now(), _wasLinked: false, pinned: false
        });
    } else {
        const n = meshNodes.get(id);
        n.hops = hops; n.rssi = rssi; n.snr = snr;
        n.msgCount++; n.lastSeen = Date.now(); n.stale = false;
        if (role) n.role = role;
    }

    const otherCount = [...meshNodes.values()].filter(n => n.id !== meshMyId && (n._fade || 0) < 1).length;
    document.getElementById('meshNodeCount').innerText = otherCount;
    updateMeshNodeList();
    updateMeshDstSelect();
    meshD3Update();
}

function updateMeshNodeList() {
    const list = document.getElementById('meshNodeList');
    if (!list) return;
    list.innerHTML = '';
    const now = Date.now();
    meshNodes.forEach(n => {
        if (n.id === meshMyId) return;
        const age      = Math.round((now - n.lastSeen) / 1000);
        const hasLinks = n._hasLinks;
        const fade     = n._fade || 0;
        const gone     = fade >= 1;
        const color    = roleColor(n.role);
        const el       = document.createElement('div');
        el.className = 'mesh-node-row' + (fade > 0 ? ' stale-row' : '') + (gone ? ' gone-row' : '');
        const roleLabel = n.role && n.role !== '?' ? ` ${n.role}` : '';
        let meta;
        if (gone) {
            meta = `lost &nbsp;·&nbsp;${age}s ago`;
        } else if (!hasLinks) {
            meta = `no links &nbsp;·&nbsp;${age}s ago`;
        } else if (n.hops === 0) {
            meta = `${n.rssi} dBm &nbsp;·&nbsp;${age}s ago`;
        } else {
            meta = `${n.hops} hop${n.hops > 1 ? 's' : ''} &nbsp;·&nbsp;${age}s ago`;
        }
        const opacity = gone ? 0.25 : (fade > 0 ? Math.max(0.4, 1 - fade) : 1);
        el.innerHTML = `
            <span class="mesh-node-id" style="color:${color};opacity:${opacity}">N${n.id}${roleLabel}</span>
            <span class="mesh-node-meta">${meta}</span>`;
        list.appendChild(el);
    });
}

function updateMeshDstSelect() {
    const sel = document.getElementById('meshDstSelect');
    if (!sel) return;
    const current = sel.value;
    sel.innerHTML = '<option value="0">broadcast</option><option value="255">echo_all [255]</option>';
    if (!writeChar && _serialMyId) {
        const selfOpt = document.createElement('option');
        selfOpt.value = 'self';
        selfOpt.textContent = `self [N${_serialMyId}]`;
        sel.appendChild(selfOpt);
    }
    meshNodes.forEach(n => {
        if (n.id === meshMyId) return;
        if ((n._fade || 0) >= 1) return;
        const opt = document.createElement('option');
        opt.value = String(n.id);
        opt.textContent = `N${n.id}`;
        sel.appendChild(opt);
    });
    // Restore previous selection if still valid
    if ([...sel.options].some(o => o.value === current)) {
        sel.value = current;
    } else {
        sel.value = '0';
        selectedDst = 0;
    }
}

function handleMeshInfo(data) {
    const match = data.match(/NODE_ID:(\d+)(?:\|SF:(\d+))?/);
    if (!match) return;
    const nodeId = parseInt(match[1]);
    if (match[2]) {
        updateSfDisplay(parseInt(match[2]));
    }
    // Parse role from MESH_INFO line
    const roleMatch = data.match(/\bROLE:(\w+)/);
    const role = roleMatch ? roleMatch[1] : 'R';

    if (nodeId === meshMyId) {
        // Update role on existing gateway node
        const gw = meshNodes.get(meshMyId);
        if (gw) {
            gw.role = role;
            gw.lastSeen = Date.now();
            gw.stale = false;
            gw.gone = false;
            meshD3Update();
        }
        return;
    }

    // Move gateway placeholder node to the real NODE_ID
    const svgEl = document.getElementById('meshSvg');
    const cx = svgEl ? svgEl.clientWidth  / 2 : 300;
    const cy = svgEl ? svgEl.clientHeight / 2 : 200;
    const oldNode = meshNodes.get(meshMyId);
    meshNodes.delete(meshMyId);
    meshMyId = nodeId;
    if (oldNode) {
        oldNode.id = meshMyId;
        oldNode.role = role;
        oldNode.fx = cx; oldNode.fy = cy;
        meshNodes.set(meshMyId, oldNode);
    } else {
        meshNodes.set(meshMyId, {
            id: meshMyId, role: role, hops: 0, rssi: 0, snr: 0, msgCount: 0, stale: false,
            x: cx, y: cy, fx: cx, fy: cy,
            vx: 0, vy: 0, lastSeen: Date.now()
        });
    }
    document.getElementById('meshMyNodeId').innerText = `N${meshMyId}`;
    log(`Gateway NODE_ID = ${meshMyId}  role=${role}`);
    meshD3Update();

    // Pull current topology snapshot from gateway
    setTimeout(async () => {
        await send('NEIGHBORS');
        await new Promise(r => setTimeout(r, 150));
        await send('ROUTES');
    }, 200);
}

function handleMeshRx(data) {
    // format: src|dst|mid|ttl|rssi|snr|payload
    const parts = data.split('|');
    if (parts.length < 7) return;
    const src     = parseInt(parts[0]);
    const dst     = parseInt(parts[1]);
    const mid     = parseInt(parts[2]);
    const ttl     = parseInt(parts[3]);
    const rssi    = parseFloat(parts[4]);
    const snr     = parseFloat(parts[5]);
    const payload = parts.slice(6).join('|');
    const hops    = TTL_DEFAULT - ttl;

    meshMsgCount++;
    document.getElementById('meshMsgCount').innerText = meshMsgCount;

    meshAddOrUpdate(src, hops, rssi, snr);

    // Direct contact: mark as genuinely seen (not via relay/route ad)
    if (hops === 0) {
        const nd = meshNodes.get(src);
        if (nd) nd._lastDirect = Date.now();
    }

    // Only draw a direct RF link when the packet arrived with 0 relays.
    // Multi-hop topology is built from MESH_ROUTE events instead.
    if (hops === 0) {
        const lkA = Math.min(src, meshMyId), lkB = Math.max(src, meshMyId);
        const ex = meshLinks.get(`${lkA}-${lkB}`) || {};
        meshLinks.set(`${lkA}-${lkB}`, { rssi, snr, sf: ex.sf, hops: 0, lastActive: Date.now() });
    } else {
        // Update RSSI on the dest end of an existing route link if present
        const lkA = Math.min(src, meshMyId), lkB = Math.max(src, meshMyId);
        const ex = meshLinks.get(`${lkA}-${lkB}`);
        if (ex) { ex.rssi = rssi; ex.snr = snr; ex.lastActive = Date.now(); }
    }

    // Particle from src to my node
    meshParticles.push({
        id: _particleId++,
        srcId: src,
        dstId: meshMyId,
        color: rssiColor(rssi),
        born: Date.now()
    });

    const hopStr = hops === 0 ? 'direct' : `${hops} hop${hops > 1 ? 's' : ''}`;
    addMeshLog(`N${src} [${hopStr}] RSSI:${rssi} SNR:${snr}  "${payload}"`, 'rx');
}

function handleMeshTx(data) {
    // format: src|dst|next_hop|mid|ttl|payload
    const parts = data.split('|');
    if (parts.length < 6) return;
    const dst     = parts[1];
    const payload = parts.slice(5).join('|');
    const dstLabel = dst === '0' ? 'broadcast' : `→ N${dst}`;
    addMeshLog(`→ TX [${dstLabel}] "${payload}"`, 'tx');
}

function addMeshLog(msg, type) {
    const log = document.getElementById('meshLog');
    if (!log) return;
    const time = new Date().toLocaleTimeString().split(' ')[0];
    const div  = document.createElement('div');
    div.className = `mesh-log-entry mesh-log-${type || 'rx'}`;
    div.innerHTML = `<span class="mesh-log-time">[${time}]</span><span>${msg}</span>`;
    log.appendChild(div);
    log.scrollTop = log.scrollHeight;
    while (log.children.length > 120) log.removeChild(log.firstChild);
}

const CONTROL_PAYLOAD_PREFIXES = [
    'CMD:', 'ENDPOINT:', 'SERVO:', 'CAPS?', 'PING',
    'F', 'B', 'L', 'R', 'S', '+', '-',
    'H:', 'V:', 'HEADING:', 'SPEED:', 'FWD:', 'BACK:',
];

function isControlPayload(text) {
    return CONTROL_PAYLOAD_PREFIXES.some(prefix => String(text).startsWith(prefix));
}

function allowAddressedControl(dst, payload) {
    if (String(dst) !== '0' || !isControlPayload(payload)) return true;
    log('Control payloads must target a specific endpoint node, not broadcast.');
    return false;
}

async function sendMesh() {
    const input = document.getElementById('meshMsgInput');
    if (!input || !input.value.trim()) return;
    const msg = input.value.trim();
    const sel = document.getElementById('meshDstSelect');
    const dst = sel ? sel.value : '0';
    if (!allowAddressedControl(dst, msg)) return;
    input.value = '';

    if (writeChar) {
        if (dst === '0') await send('SEND_MESH:' + msg);
        else await send(`SEND_NODE:${dst}:${msg}`);
        return;
    }
    if (_serialWriter) {
        if (!_serialMyId) {
            log('Serial connected, but mesh app is not detected yet. Wait for "Node ..." or "TX H ..." before sending.');
            return;
        }
        if (dst === '0' || dst === 'self') await _serialWriter.write(msg + '\n');
        else await _serialWriter.write(`TO:${dst}:${msg}\n`);
        const serialCmd = dst === '0' || dst === 'self' ? msg : `TO:${dst}:${msg}`;
        addMeshLog(`→ serial: "${serialCmd}"`, 'tx');
        // Mirror as chat bubble in serial page (save/restore active conv)
        const meshConvId = (dst === '0' || dst === 'self') ? 0 : parseInt(dst);
        if (typeof _serialEnsureConv === 'function') _serialEnsureConv(meshConvId);
        if (typeof addSerialChatBubble === 'function') {
            const prevConv = _serialActiveConv;
            _serialActiveConv = meshConvId;
            addSerialChatBubble(msg, 'out');
            _serialActiveConv = prevConv;
        }
        return;
    }
    log('No active BLE or serial transport.');
}

function selectedMeshDestination() {
    const sel = document.getElementById('meshDstSelect');
    return sel ? sel.value : '0';
}

async function sendEndpointDebug(action) {
    const dst = selectedMeshDestination();
    if (dst === '0') {
        log('Select a specific endpoint node before sending debug commands.');
        return;
    }
    let payload = `ENDPOINT:DEBUG:${action}`;
    if (action === 'ON') {
        const target = meshMyId && meshMyId > 0 ? meshMyId : 1;
        payload += `:${target}`;
    }
    addMeshLog(`→ CTRL [N${dst}] "${payload}"`, 'tx');
    if (writeChar) {
        await send(`SEND_NODE:${dst}:${payload}`);
        return;
    }
    if (_serialWriter) {
        if (!_serialMyId) {
            log('Serial connected, but mesh app is not detected yet. Wait for "Node ..." or "TX H ..." before debug commands.');
            return;
        }
        const localSelf = dst === 'self' || (_serialMyId && String(dst) === String(_serialMyId));
        if (localSelf) {
            const localCmd = action === 'ON'
                ? `DEBUG:ON:${meshMyId && meshMyId > 0 ? meshMyId : 1}`
                : `DEBUG:${action}`;
            await _serialWriter.write(localCmd + '\n');
            addMeshLog(`→ serial: "${localCmd}"`, 'tx');
        } else {
            await _serialWriter.write(`TO:${dst}:${payload}\n`);
            addMeshLog(`→ serial: "TO:${dst}:${payload}"`, 'tx');
        }
        return;
    }
    log('No active BLE or serial transport.');
}

// ── Topology reporting toggle ───────────────────────────────────────────────

let _topoReporting = true;

async function toggleTopoReporting() {
    _topoReporting = !_topoReporting;
    const cmd = _topoReporting ? 'TOPO:ON' : 'TOPO:OFF';
    const btn = document.getElementById('topoToggleBtn');
    if (btn) {
        btn.textContent = _topoReporting ? 'topo: on' : 'topo: off';
        btn.style.background = _topoReporting ? 'var(--ok)' : 'var(--text-dim)';
    }
    await _sendTopoCmd(cmd);
    log(`topology reporting ${_topoReporting ? 'enabled' : 'disabled'}`);
}

async function setTopoInterval() {
    const input = document.getElementById('topoIntervalInput');
    const secs = parseInt(input?.value || '0', 10);
    if (isNaN(secs) || secs < 0) return;
    await _sendTopoCmd(`TOPO:INTERVAL:${secs}`);
    log(`topology interval set to ${secs}s`);
}

async function _sendTopoCmd(cmd) {
    if (writeChar) {
        await send(`SEND_MESH:${cmd}`);
    } else if (_serialWriter && _serialMyId) {
        await _serialWriter.write(cmd + '\n');
        addMeshLog(`→ serial: "${cmd}"`, 'tx');
    }
}

// ── SF control ──────────────────────────────────────────────────────────────

function setSfManual(value) {
    const cmd = value === 'AUTO' ? 'SF:AUTO' : `SF:${value}`;
    _sendTopoCmd(cmd);
}

function updateSfDisplay(sf) {
    const el = document.getElementById('meshSfDisplay');
    if (el) el.innerText = `SF${sf}`;
}

// =============================================
// SERIAL (ESP32)
// =============================================
let _serialReader = null;

async function connectSerial() {
    if (!navigator.serial) { log('Web Serial requires Chrome 89+'); return; }
    try {
        _serialPort = await navigator.serial.requestPort();
        await _serialPort.open({ baudRate: 115200 });

        // TX: PC → ESP32
        const enc = new TextEncoderStream();
        enc.readable.pipeTo(_serialPort.writable);
        _serialWriter = enc.writable.getWriter();

        // RX: ESP32 → dashboard log
        const dec = new TextDecoderStream();
        _serialPort.readable.pipeTo(dec.writable);
        _serialReader = dec.readable.getReader();
        _serialReadLoop(_serialReader);

        document.getElementById('serialSendRow').style.display = 'flex';
        document.getElementById('serialBtn').textContent = 'disconnect_serial';
        document.getElementById('serialBtn').onclick = disconnectSerial;
        _serialTabSetUI(true);
        log('ESP32 serial connected (TX + RX)');
        appendMonitorLine(document.getElementById('serialRawLog'), 'serial connected', '', 300);
    } catch (e) {
        if (e.name !== 'NotFoundError') log('Serial error: ' + e.message);
    }
}

function normalizeSerialMeshLine(line) {
    return String(line)
        // CircuitPython can emit terminal-title OSC sequences around reload output.
        .replace(/\x1B\][\s\S]*?(?:\x07|\x1B\\)/g, '')
        // Some browsers/log paths surface the OSC body without the leading ESC.
        .replace(/\]0;[^\[]*(?=\[)/g, '')
        .replace(/\x1B\[[0-?]*[ -/]*[@-~]/g, '')
        .replace(/^\[\s*\d+(?:\.\d+)?\]\s*/, '')
        .trim();
}

async function _serialReadLoop(reader) {
    let buf = '';
    try {
        while (true) {
            const { value, done } = await reader.read();
            if (done) break;
            buf += value;
            const lines = buf.split('\n');
            buf = lines.pop();
            lines.forEach(line => {
                try {
                const t = line.trim();
                if (!t) return;
                const parsed = normalizeSerialMeshLine(t);
                if (!parsed) return;

                // Classify for mesh log colour
                const type = parsed.startsWith('TX') ? 'tx'
                           : parsed.startsWith('RX')  ? 'rx'
                           : 'rt';
                addMeshLog(`[esp32] ${t}`, type);

                // Raw terminal in serial tab
                const rawBox = document.getElementById('serialRawLog');
                if (rawBox) {
                    appendMonitorLine(
                        rawBox,
                        t,
                        parsed.startsWith('RX') ? '' : parsed.startsWith('TX') ? ' monitor-tx' : '',
                        300
                    );
                }

                // Parse DELIVER → incoming chat bubble (new: "DELIVER C N1→N2 'payload'")
                const dlv = parsed.match(/DELIVER\s+(\w)\s+N(\d+)→N(\d+)\s+'?(.*?)'?\s*$/);
                if (dlv) {
                    const _src = parseInt(dlv[2]), _dst = parseInt(dlv[3]);
                    addSerialChatBubble(dlv[4], 'in', _dst === 0 ? 0 : _src);
                }

                // Parse RX H / RX D → node discovery for dst selector
                const rxNode = parsed.match(/RX_[HD]\s+N(\d+)/);
                if (rxNode) _serialTabNodeAdd(parseInt(rxNode[1]));

                // ── Serial → mesh viz ─────────────────────────────────────
                // Node identity: MESH_INFO, TX_H, or startup "Node X role=Y"
                const mStart = parsed.match(/^Node (\d+)\s+role=(\w)/);
                if (mStart) _serialMeshSetId(parseInt(mStart[1]), mStart[2]);
                const mInfo = parsed.match(/MESH_INFO:NODE_ID:(\d+)/);
                if (mInfo) {
                    const rm = parsed.match(/\bROLE:(\w)/);
                    _serialMeshSetId(parseInt(mInfo[1]), rm ? rm[1] : null);
                }
                // TX_H format: "TX_H N2|C|SF7" (from log_event)
                const mId = parsed.match(/TX_H N(\d+)\|(\w)\|/);
                if (mId) _serialMeshSetId(parseInt(mId[1]), mId[2]);

                // RX_H format: "RX_H N1|E|rssi=-79 snr=13" (from log_event)
                const mH = parsed.match(/RX_H N(\d+)\|(\w)\|rssi=(-?\d+)\s+snr=([-\d.]+)/);
                if (mH) _serialMeshNeighbor(parseInt(mH[1]), parseInt(mH[3]), parseFloat(mH[4]), mH[2]);

                // RX WELCOME: role learned from welcome (unchanged print)
                const mW = parsed.match(/RX WELCOME from N(\d+)\s+role=(\w)/);
                if (mW) _serialMeshUpdateRole(parseInt(mW[1]), mW[2]);

                const mNb = parsed.match(/^NEIGHBOR:N(\d+)\|RSSI:(-?\d+)\|SNR:([-\d.]+)/);
                if (mNb) _serialMeshNeighbor(parseInt(mNb[1]), parseInt(mNb[2]), parseFloat(mNb[3]));

                // RX R format: "RX R N1←N2 hops=1 mid=3 →nh=N1 total=1 [NEW]" or "[known]"
                const mR = parsed.match(/RX R N(\d+)←N\d+\s+hops=\d+\s+mid=\d+\s+→nh=N(\d+)\s+total=(\d+)\s+\[(?:NEW|known)\]/);
                if (mR) _serialMeshRoute(parseInt(mR[1]), parseInt(mR[2]), parseInt(mR[3]));

                const mRt = parsed.match(/^ROUTE:N(\d+)\|NH:N(\d+)\|HOPS:(\d+)/);
                if (mRt) _serialMeshRoute(parseInt(mRt[1]), parseInt(mRt[2]), parseInt(mRt[3]));

                // RX D format: "RX D N4→N3→N1 mid=5 ttl=4 rssi=-80 snr=13.0 'payload'"
                const mD = parsed.match(/RX D N(\d+)→(?:N(\d+)→)?N(\d+)\s+mid=\d+\s+ttl=(\d+)\s+rssi=(-?\d+)\s+snr=([-\d.]+)/);
                if (mD) _serialMeshData(parseInt(mD[1]), parseInt(mD[4]), parseInt(mD[5]), parseFloat(mD[6]));

                // RX D with WELCOME payload
                const mDw = parsed.match(/RX D N(\d+).*?'WELCOME:(\w)'/);
                if (mDw) _serialMeshUpdateRole(parseInt(mDw[1]), mDw[2]);

                // SF change: "SF_CHG 7→8" or "SF: locked to 8 (local)" or "SF: mode=auto (local)"
                const mSf = parsed.match(/SF_CHG\s+\d+→(\d+)/);
                if (mSf) updateSfDisplay(parseInt(mSf[1]));
                const mSfLock = parsed.match(/SF:\s+locked\s+to\s+(\d+)/);
                if (mSfLock) updateSfDisplay(parseInt(mSfLock[1]));
                const mSfAuto = parsed.match(/SF:\s+mode=auto/);
                if (mSfAuto) {
                    const sfSel = document.getElementById('sfSelect');
                    if (sfSel) sfSel.value = 'AUTO';
                }

                const mTopology = parsed.match(/^MESH_TOPOLOGY:(.*)$/);
                if (mTopology) handleMeshTopology(mTopology[1]);

                // TOPO_EDGE: serial topology dump (from serial TOPOLOGY command)
                const mTe = parsed.match(/^TOPO_EDGE:N(\d+)-N(\d+)\|RSSI:(-?\d+)(?:\|SNR:([-\d.]+))?/);
                if (mTe) {
                    const na = parseInt(mTe[1]), nb = parseInt(mTe[2]), r = parseInt(mTe[3]);
                    const s = mTe[4] != null ? parseFloat(mTe[4]) : null;
                    if (!meshGraph.has(na)) meshGraph.set(na, new Map());
                    if (!meshGraph.has(nb)) meshGraph.set(nb, new Map());
                    meshGraph.get(na).set(nb, { rssi: r, snr: s, lastActive: Date.now() });
                    meshGraph.get(nb).set(na, { rssi: r, snr: s, lastActive: Date.now() });
                    if (!meshNodes.has(na)) meshAddOrUpdate(na, 1, 0, null);
                    else { meshNodes.get(na).lastSeen = Date.now(); meshNodes.get(na).stale = false; }
                    if (!meshNodes.has(nb)) meshAddOrUpdate(nb, 1, 0, null);
                    else { meshNodes.get(nb).lastSeen = Date.now(); meshNodes.get(nb).stale = false; }
                    meshD3Update();
                }
                } catch (err) {
                    log('Serial parse/render error: ' + (err && err.message ? err.message : err));
                }
            });
        }
    } catch (_) { /* port closed */ }
}

async function disconnectSerial() {
    // Clear state first so reconnect works even if close() throws
    const reader = _serialReader; _serialReader = null;
    const writer = _serialWriter; _serialWriter = null;
    const port   = _serialPort;   _serialPort   = null;
    try { if (reader) await reader.cancel(); } catch (e) { /* ignore */ }
    try { if (writer) await writer.close();   } catch (e) { /* ignore */ }
    try { if (port)   await port.close();     } catch (e) { /* ignore */ }
    document.getElementById('serialSendRow').style.display = 'none';
    const btn = document.getElementById('serialBtn');
    if (btn) { btn.textContent = 'Connect Serial'; btn.onclick = connectSerial; }
    _serialTabSetUI(false);
    log('ESP32 serial disconnected');
    appendMonitorLine(document.getElementById('serialRawLog'), 'serial disconnected', '', 300);
}

async function sendSerial(msg) {
    const input = document.getElementById('serialInput');
    const text  = msg !== undefined ? msg : (input ? input.value.trim() : '');
    if (!text || !_serialWriter) return;
    if (!_serialMyId) {
        log('Serial connected, but mesh app is not detected yet. Wait for "Node ..." or "TX H ..." before sending.');
        return;
    }
    try {
        await _serialWriter.write(text + '\n');
        addMeshLog(`→ ESP32 serial: "${text}"`, 'tx');
        if (input) input.value = '';
    } catch (e) {
        log('Serial write error: ' + e.message);
    }
}

// =============================================
// SERIAL → MESH VIZ
// =============================================
let _serialMyId   = null;
let _serialMyRole = '?';

function _serialMeshSetId(id, role) {
    if (_serialMyId === id && (role == null || _serialMyRole === role)) {
        const n = meshNodes.get(id);
        if (n) {
            n.lastSeen = Date.now();
            n.stale = false;
            n.gone = false;
            if (role != null) n.role = role;
            meshD3Update();
        }
        return;
    }
    if (role != null) _serialMyRole = role;
    if (_serialMyId === id) {
        // same id, role updated — just refresh the node
        const n = meshNodes.get(id);
        if (n) {
            n.role = _serialMyRole;
            n.lastSeen = Date.now();
            n.stale = false;
            n.gone = false;
            meshD3Update();
        }
        return;
    }
    _serialMyId = id;
    if (writeChar) return; // BLE active — it owns the viz
    meshMyId = id;
    document.getElementById('meshMyNodeId').innerText = `N${id}`;
    meshNodes.clear(); meshLinks.clear(); meshParticles.length = 0;
    meshMsgCount = 0;
    document.getElementById('meshMsgCount').innerText = '0';
    document.getElementById('meshNodeCount').innerText = '0';
    const svgEl = document.getElementById('meshSvg');
    const cx = svgEl ? svgEl.clientWidth / 2 : 300;
    const cy = svgEl ? svgEl.clientHeight / 2 : 200;
    meshNodes.set(id, { id, hops: 0, rssi: 0, snr: 0, msgCount: 0,
        role: _serialMyRole, stale: false,
        x: cx, y: cy, fx: cx, fy: cy, vx: 0, vy: 0, lastSeen: Date.now() });
    meshD3Update();
    log(`serial node: N${id}  role=${_serialMyRole}`);
}

function _serialMeshNeighbor(nid, rssi, snr, role) {
    if (writeChar) return;
    meshAddOrUpdate(nid, 1, rssi, snr, role);
    const nd = meshNodes.get(nid);
    if (nd) nd._lastDirect = Date.now();  // direct hello = real contact
    if (_serialMyId) {
        const a = Math.min(nid, _serialMyId), b = Math.max(nid, _serialMyId);
        meshLinks.set(`${a}-${b}`, { rssi, snr, hops: 0, lastActive: Date.now() });
        meshD3Update();
    }
}

function _serialMeshUpdateRole(nid, role) {
    if (writeChar) return;
    const n = meshNodes.get(nid);
    if (n && role) { n.role = role; meshD3Update(); }
}

function _serialMeshRoute(orig, nh, totalHops) {
    if (writeChar) return;
    if (!meshNodes.has(orig)) meshAddOrUpdate(orig, totalHops, 0, 0);
    else {
        const n = meshNodes.get(orig);
        n.hops = totalHops;
        n.lastSeen = Date.now();
        n.stale = false;
        n.gone = false;
    }
    if (_serialMyId && nh !== _serialMyId && !meshNodes.has(nh))
        meshAddOrUpdate(nh, Math.max(1, totalHops - 1), 0, 0);
    else if (_serialMyId && nh !== _serialMyId) {
        const n = meshNodes.get(nh);
        if (n) {
            if (Math.max(1, totalHops - 1) < (n.hops || 99)) n.hops = Math.max(1, totalHops - 1);
            n.lastSeen = Date.now();
            n.stale = false;
            n.gone = false;
        }
    }

    // Direct route ads are reported as orig == next_hop. Draw local <-> orig,
    // not a self-link at orig, otherwise labels render on top of the node.
    const linkAId = orig === nh ? meshMyId : orig;
    const linkBId = orig === nh ? orig : nh;
    const a = Math.min(linkAId, linkBId), b = Math.max(linkAId, linkBId);
    const existing = meshLinks.get(`${a}-${b}`);
    meshLinks.set(`${a}-${b}`, {
        rssi: existing ? existing.rssi : 0,
        snr:  existing ? existing.snr  : null,
        hops: totalHops - 1,
        lastActive: Date.now()
    });
    updateMeshNodeList(); updateMeshDstSelect(); meshD3Update();
}

function _serialMeshData(src, ttl, rssi, snr) {
    if (writeChar) return;
    const hops = TTL_DEFAULT - ttl;
    meshAddOrUpdate(src, hops > 0 ? hops : 1, rssi, (snr != null) ? snr : null);
    const nd = meshNodes.get(src);
    if (nd) nd._lastDirect = Date.now();  // direct data = real contact
    meshMsgCount++;
    document.getElementById('meshMsgCount').innerText = meshMsgCount;
}

// =============================================
// SERIAL TAB — per-node conversations
// =============================================
let _serialActiveConv = 0;  // 0 = broadcast

function _serialTabSetUI(connected) {
    const btn   = document.getElementById('serialTabConnBtn');
    const badge = document.getElementById('serialTabBadge');
    if (btn)   btn.textContent = connected ? 'disconnect_usb' : 'connect_usb';
    if (badge) { badge.textContent = connected ? 'connected' : 'disconnected'; badge.style.color = connected ? 'var(--ok)' : ''; }
}

function _serialEnsureConv(id) {
    if (document.getElementById(`serialChat-${id}`)) return;

    const pane = document.createElement('div');
    pane.id = `serialChat-${id}`;
    pane.className = 'chat-area serial-chat-pane';
    document.getElementById('serialChatWrap').appendChild(pane);

    const item = document.createElement('div');
    item.className = 'serial-conv-item';
    item.dataset.convid = String(id);
    item.onclick = () => serialSelectConv(id);
    item.innerHTML = `<span class="conv-name">${id}</span><span class="conv-badge" id="convBadge-${id}"></span>`;
    document.getElementById('serialConvList').appendChild(item);
}

function _serialTabNodeAdd(id) {
    _serialEnsureConv(id);
}

function serialSelectConv(id) {
    _serialActiveConv = id;
    document.querySelectorAll('.serial-chat-pane').forEach(p => p.classList.remove('active-pane'));
    const pane = document.getElementById(`serialChat-${id}`);
    if (pane) pane.classList.add('active-pane');
    document.querySelectorAll('.serial-conv-item').forEach(el => el.classList.remove('active'));
    document.querySelectorAll(`.serial-conv-item[data-convid="${id}"]`).forEach(el => el.classList.add('active'));
    const title = document.getElementById('serialChatTitle');
    if (title) title.textContent = id === 0 ? 'broadcast' : String(id);
    const badge = document.getElementById(`convBadge-${id}`);
    if (badge) badge.textContent = '';
}

function addSerialChatBubble(text, type, srcId) {
    const convId = type === 'in' ? (srcId ?? 0) : _serialActiveConv;
    if (type === 'in') _serialEnsureConv(convId);

    const box = document.getElementById(`serialChat-${convId}`);
    if (!box) return;
    if (box.querySelector('.chat-placeholder')) box.innerHTML = '';

    const div = document.createElement('div');
    div.className = `msg ${type}`;
    const txt = document.createElement('span');
    txt.textContent = text;
    div.appendChild(txt);
    box.appendChild(div);
    box.scrollTop = box.scrollHeight;

    if (type === 'in' && convId !== _serialActiveConv) {
        const badge = document.getElementById(`convBadge-${convId}`);
        if (badge) badge.textContent = (parseInt(badge.textContent) || 0) + 1;
    }
}

async function serialTabToggle() {
    if (_serialPort) await disconnectSerial();
    else             await connectSerial();
}

async function serialTabSend() {
    const input = document.getElementById('serialMsgInput');
    if (!input || !input.value.trim()) return;
    if (!_serialWriter) { log('Serial not connected'); return; }
    if (!_serialMyId) {
        log('Serial connected, but mesh app is not detected yet. Wait for "Node ..." or "TX H ..." before sending.');
        return;
    }

    const text = input.value.trim();
    const dst  = _serialActiveConv;
    if (!allowAddressedControl(dst, text)) return;
    const cmd  = dst === 0 ? text : `TO:${dst}:${text}`;

    try {
        await _serialWriter.write(cmd + '\n');
        addSerialChatBubble(text, 'out', null);
        addMeshLog(`→ ESP32 serial: "${cmd}"`, 'tx');
    } catch (e) { log('Serial write error: ' + e.message); }
    input.value = '';
}


// =============================================
// FIRMWARE FLASH  — persistent CIRCUITPY handles via IndexedDB
// =============================================

// ── IndexedDB helpers ─────────────────────────────────────────────────────────
function _dbOpen() {
    return new Promise((res, rej) => {
        const req = indexedDB.open('mesh-flash-v1', 1);
        req.onupgradeneeded = e => e.target.result.createObjectStore('handles');
        req.onsuccess  = e => res(e.target.result);
        req.onerror    = e => rej(e.target.error);
    });
}
async function _handleGet(key) {
    try {
        const db = await _dbOpen();
        return await new Promise(res => {
            const tx = db.transaction('handles', 'readonly');
            tx.objectStore('handles').get(key).onsuccess = e => res(e.target.result ?? null);
        });
    } catch { return null; }
}
async function _handleSet(key, handle) {
    try {
        const db = await _dbOpen();
        await new Promise((res, rej) => {
            const tx = db.transaction('handles', 'readwrite');
            tx.objectStore('handles').put(handle, key);
            tx.oncomplete = res; tx.onerror = rej;
        });
    } catch { /* non-fatal */ }
}
async function _handleDel(key) {
    try {
        const db = await _dbOpen();
        await new Promise((res, rej) => {
            const tx = db.transaction('handles', 'readwrite');
            tx.objectStore('handles').delete(key);
            tx.oncomplete = res; tx.onerror = rej;
        });
    } catch { /* non-fatal */ }
}

// Verify or request write permission. Returns the handle or null.
async function _verifyPermission(handle) {
    const opts = { mode: 'readwrite' };
    if ((await handle.queryPermission(opts)) === 'granted') return handle;
    if ((await handle.requestPermission(opts)) === 'granted') return handle;
    return null;
}

async function _probeCircuitPyHandle(handle) {
    try {
        // boot_out.txt is normally present on CIRCUITPY and is safe to read.
        await handle.getFileHandle('boot_out.txt');
        return true;
    } catch {
        return false;
    }
}

// ── Drive status UI ───────────────────────────────────────────────────────────
async function _refreshDriveStatus(board) {
    const handle = await _handleGet('drive-' + board);
    const nameEl   = document.getElementById('driveName-' + board);
    const forgetEl = document.getElementById('forgetBtn-' + board);
    if (!nameEl) return;
    if (handle) {
        nameEl.textContent = handle.name;
        nameEl.style.color = 'var(--accent)';
        if (forgetEl) forgetEl.style.display = 'inline-block';
    } else {
        nameEl.textContent = '– (first flash: pick drive)';
        nameEl.style.color = '';
        if (forgetEl) forgetEl.style.display = 'none';
    }
}

async function forgetDrive(board) {
    await _handleDel('drive-' + board);
    await _refreshDriveStatus(board);
    log(`Drive forgotten for ${board}.`);
}

// ── Variant / node-id toggles ─────────────────────────────────────────────────
let _boardRoles = {
    nrf: 'C',
    esp32: 'R',
};
let _selectedFlashBoard = 'nrf';
let _flashNodeId  = 1;
let _controllerId = 1;   // auto-set when flashing a controller; used by endpoints to know where to report

const BOARD_ROLE_OPTIONS = {
    nrf: ['C', 'E'],
    esp32: ['C', 'R', 'E'],
};

function setFlashNodeId(n, btn) {
    _flashNodeId = n;
    btn.closest('#nodeIdCtrl').querySelectorAll('.var-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
}

function setFlashBoard(board, btn) {
    _selectedFlashBoard = board;
    btn.closest('#boardCtrl').querySelectorAll('.var-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    renderRoleButtons();
    updateBoardRoleHints();
    updateFlashButtonLabel();
}

function setBoardRole(board, role, btn) {
    _boardRoles[board] = role;
    btn.closest('.variant-ctrl').querySelectorAll('.var-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    updateBoardRoleHints();
    updateFlashButtonLabel();
}

function renderRoleButtons() {
    const roleCtrl = document.getElementById('roleCtrl');
    if (!roleCtrl) return;
    roleCtrl.innerHTML = '';
    const board = _selectedFlashBoard;
    const selectedRole = _boardRoles[board];
    BOARD_ROLE_OPTIONS[board].forEach(role => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'var-btn' + (role === selectedRole ? ' active' : '');
        button.textContent = role;
        button.onclick = () => setBoardRole(board, role, button);
        roleCtrl.appendChild(button);
    });
}

function updateBoardRoleHints() {
    const hint = document.getElementById('flashRoleHint');
    if (!hint) return;
    const board = _selectedFlashBoard;
    const role = _boardRoles[board];
    if (board === 'nrf') {
        if (role === 'E') hint.textContent = '// nRF endpoint — software endpoint, useful for packet tests';
        else hint.textContent = '// BLE gateway controller, recommended default for nRF52840';
        return;
    }
    if (role === 'C') hint.textContent = '// ESP32 controller — supported, but nRF is the preferred BLE gateway';
    else if (role === 'E') hint.textContent = '// endpoint node — addressed CAPS?, PING, SERVO:<angle>';
    else hint.textContent = '// relay node only routes and forwards addressed packets';
}

function updateFlashButtonLabel() {
    const button = document.getElementById('btnFlashSelected');
    if (!button) return;
    const label = _selectedFlashBoard === 'nrf' ? 'flash nrf52840' : 'flash esp32_s3';
    button.innerHTML = `
        <svg viewBox="0 0 24 24" width="12" height="12" fill="currentColor" style="margin-right:5px">
            <path d="M19.35 10.04A7.49 7.49 0 0 0 12 4C9.11 4 6.6 5.64 5.35 8.04A5.994 5.994 0 0 0 0 14c0 3.31 2.69 6 6 6h13c2.76 0 5-2.24 5-5 0-2.64-2.05-4.78-4.65-4.96zM17 13l-5 5-5-5h3V9h4v4h3z"/>
        </svg>
        <span id="btnFlashSelectedLabel">${label}</span>
    `;
}

const STRUCTURED_FW_FILES = [
    ['../toDevice/sx1262.py',    'sx1262.py'],
    ['../toDevice/mesh_core.py', 'mesh_core.py'],
    ['../toDevice/code.py',      'code.py'],
];

function firmwareSettings(board) {
    const role = _boardRoles[board];
    // When flashing a controller, remember its ID so endpoints know where to report
    if (role === 'C') _controllerId = _flashNodeId;
    return {
        groupId: parseInt(document.getElementById('gid')?.value || '13', 10),
        nodeId: _flashNodeId,
        boardProfile: board === 'nrf' ? 'nrf52840_sx1262' : 'esp32_sx1262',
        role,
        controllerId: _controllerId,
    };
}

function validateFirmwareSettings(settings) {
    // No restrictions — any role can use any node ID.
}

function pythonBool(value) {
    return value ? 'True' : 'False';
}

function patchFirmwareSettings(path, content, settings) {
    if (path !== 'mesh_core.py') return content;
    return content
        .replace(/^GROUP_ID\s*=\s*\d+/m, `GROUP_ID = ${settings.groupId}`)
        .replace(/^NODE_ID\s*=\s*\d+/m, `NODE_ID = ${settings.nodeId}`)
        .replace(/^BOARD_PROFILE\s*=\s*["'][^"']+["'].*$/m, `BOARD_PROFILE = "${settings.boardProfile}"`)
        .replace(/^ROLE\s*=\s*["'][^"']+["'].*$/m, `ROLE = "${settings.role}"`)
        .replace(/^ALLOW_EXTERNAL_COMMANDS\s*=.*$/m, `ALLOW_EXTERNAL_COMMANDS = ${pythonBool(settings.role === 'C')}`)
        .replace(/^REPORT_TOPOLOGY\s*=.*$/m, `REPORT_TOPOLOGY = ${pythonBool(settings.role !== 'C')}`)
        .replace(/^CONTROLLER_ID\s*=\s*\d+/m, `CONTROLLER_ID = ${settings.controllerId}`);
}

function orderFirmwareForWrite(firmware) {
    // Write the entrypoint last so CIRCUITPY does not reload mid-flash.
    return [...firmware].sort((a, b) => {
        if (a[0] === 'code.py') return 1;
        if (b[0] === 'code.py') return -1;
        return a[0].localeCompare(b[0]);
    });
}

async function getSubdirectory(root, path) {
    let dir = root;
    if (!path) return dir;
    for (const part of path.split('/')) {
        if (part) dir = await dir.getDirectoryHandle(part, { create: true });
    }
    return dir;
}

async function writeFirmwareFile(root, path, text) {
    const slashAt = path.lastIndexOf('/');
    const dirPath = slashAt >= 0 ? path.slice(0, slashAt) : '';
    const fileName = slashAt >= 0 ? path.slice(slashAt + 1) : path;
    const dir = await getSubdirectory(root, dirPath);
    const fh = await dir.getFileHandle(fileName, { create: true });
    const wr = await fh.createWritable();
    await wr.write(text);
    await wr.close();
}

async function resolveFlashDirectory(board, label) {
    let destDir = await _handleGet('drive-' + board);
    if (destDir) {
        destDir = await _verifyPermission(destDir);
    }
    if (destDir && !(await _probeCircuitPyHandle(destDir))) {
        log(`[Flash ${label}] Stored drive handle is stale. Re-select the CIRCUITPY drive.`);
        await _handleDel('drive-' + board);
        await _refreshDriveStatus(board);
        destDir = null;
    }
    if (!destDir) {
        log(`[Flash ${label}] Select the CIRCUITPY drive…`);
        destDir = await window.showDirectoryPicker({ id: 'circuitpy-' + board, mode: 'readwrite' });
        destDir = await _verifyPermission(destDir);
        if (!destDir) throw new Error('Write permission was not granted for the selected CIRCUITPY drive');
        if (!(await _probeCircuitPyHandle(destDir))) {
            throw new Error('Selected directory does not look like a CIRCUITPY drive');
        }
        await _handleSet('drive-' + board, destDir);
        await _refreshDriveStatus(board);
    }
    return destDir;
}

function flashSelectedDevice() {
    return flashDevice(_selectedFlashBoard);
}

// ── Main flash function ───────────────────────────────────────────────────────
async function flashDevice(board) {
    if (!window.showDirectoryPicker) {
        log('Flash requires Chrome 86+ with File System Access API.');
        return;
    }

    const settings = firmwareSettings(board);
    try {
        validateFirmwareSettings(settings);
    } catch (e) {
        log(`Flash error: ${e.message}`);
        return;
    }
    const label = `${board === 'nrf' ? 'nRF52840' : 'ESP32-S3'} ${settings.role}`;
    const btns    = document.querySelectorAll('.btn-flash');
    btns.forEach(b => b.classList.add('flashing'));

    try {
        // ── Fetch firmware files ───────────────────────────────────────────────
        log(`[Flash ${label}] Fetching firmware (G${settings.groupId}, N${settings.nodeId})…`);
        const firmware = await Promise.all(STRUCTURED_FW_FILES.map(async ([source, target]) => {
            const resp = await fetch(source);
            if (!resp.ok) throw new Error(`Cannot fetch ${source} (${resp.status})`);
            const text = await resp.text();
            return [target, patchFirmwareSettings(target, text, settings)];
        })).then(orderFirmwareForWrite);

        // ── Resolve CIRCUITPY drive handle ────────────────────────────────────
        const destDir = await resolveFlashDirectory(board, label);

        // ── Write files (3 files to root, no subdirectories) ──────────────────
        for (const [target, text] of firmware) {
            log(`[Flash ${label}] Writing ${target}…`);
            const fh = await destDir.getFileHandle(target, { create: true });
            const wr = await fh.createWritable();
            await wr.write(text);
            await wr.close();
        }

        log(`✓ ${label} N${settings.nodeId} → ${destDir.name}/  (board restarts)`);
    } catch (e) {
        if (e.name !== 'AbortError') log(`Flash error: ${e.message}`);
    } finally {
        btns.forEach(b => b.classList.remove('flashing'));
    }
}

// =============================================
// LOG FILE MANAGEMENT
// =============================================
async function downloadLog(board) {
    let dir = await _handleGet('drive-' + board);
    if (dir) dir = await _verifyPermission(dir);
    if (!dir) { log('Select drive first (flash once to remember it).'); return; }
    try {
        const fh   = await dir.getFileHandle('log.txt');
        const file = await fh.getFile();
        const text = await file.text();
        const a    = document.createElement('a');
        a.href     = URL.createObjectURL(new Blob([text], { type: 'text/plain' }));
        a.download = `log_${board}_${new Date().toISOString().slice(0,19).replace(/:/g,'-')}.txt`;
        document.body.appendChild(a); a.click(); document.body.removeChild(a);
        log(`✓ log.txt downloaded (${text.length} bytes)`);
    } catch (e) { log(`Download log error: ${e.message}`); }
}

// =============================================
// PARROT TESTS
// =============================================
async function parrotTest() {
    if (!writeChar) { log("Not connected"); return; }
    const tag = Date.now() % 10000;
    log(`BLE parrot → sending PARROT:${tag} …`);
    await send(`PARROT:${tag}`);
}

async function loraParrotTest() {
    if (!writeChar) { log("Not connected"); return; }
    const tag = Date.now() % 10000;
    log(`LoRa parrot → sending PARROT:${tag} over mesh …`);
    await send(`SEND_MESH:PARROT:${tag}`);
}

// =============================================
// INITIALIZATION

// ═══════════════════════════════════════════════════════════════════════════════
// CONTROL TAB — rover waypoint planner, compass, grid map
// ═══════════════════════════════════════════════════════════════════════════════

let _ctlBearing = 0;          // current compass bearing (0=right/E, 90=up/N)
let _ctlSpeed   = 2.5;        // current speed
let _ctlRoverX  = 350, _ctlRoverY = 280;  // rover position (canvas center)
let _ctlMoveType = 'time';    // 'time' or 'distance'
let _waypoints  = [];          // [{bearing, distance, speed, sent}]
let _ctlPending = false;       // waiting for ACK
let _ctlAckTimer = null;

function initControlTab() {
    drawCompass();
    updateControlMap();
    updateWaypointList();
    updateControlDstSelect();
    _updateControlLock();
    // Init rover at canvas center
    const canvas = document.getElementById('controlMap');
    if (canvas) { _ctlRoverX = canvas.width / 2; _ctlRoverY = canvas.height / 2; }
}

function updateControlDstSelect() {
    const sel = document.getElementById('controlDstSelect');
    if (!sel) return;
    const cur = sel.value;
    sel.innerHTML = '<option value="0">-- select node --</option>';
    const now = Date.now();
    meshNodes.forEach(n => {
        if (n.id === meshMyId) return;
        if ((n._fade || 0) >= 1) return;
        const opt = document.createElement('option');
        opt.value = String(n.id);
        opt.textContent = 'N' + n.id + (n.role ? ' [' + n.role + ']' : '');
        sel.appendChild(opt);
    });
    if ([...sel.options].some(o => o.value === cur)) sel.value = cur;
    _updateControlLock();
}

// ── Compass ──────────────────────────────────────────────────────────────

function drawCompass() {
    const g = document.getElementById('compassTicks');
    if (!g) return;
    g.innerHTML = '';
    for (let d = 0; d < 360; d += 5) {
        const rad = d * Math.PI / 180;
        const inner = (d % 15 === 0) ? 56 : (d % 5 === 0 ? 62 : 66);
        const x1 = 80 + Math.cos(rad) * inner;
        const y1 = 80 - Math.sin(rad) * inner;
        const x2 = 80 + Math.cos(rad) * 70;
        const y2 = 80 - Math.sin(rad) * 70;
        const tick = document.createElementNS('http://www.w3.org/2000/svg', 'line');
        tick.setAttribute('x1', x1); tick.setAttribute('y1', y1);
        tick.setAttribute('x2', x2); tick.setAttribute('y2', y2);
        tick.setAttribute('stroke', d % 15 === 0 ? '#656D76' : '#D0D7DE');
        tick.setAttribute('stroke-width', d % 15 === 0 ? '1.2' : '0.5');
        g.appendChild(tick);
    }
    // Labels at 0/90/180/270
    const labels = [[0,'E'],[90,'N'],[180,'W'],[270,'S']];
    labels.forEach(([d, lbl]) => {
        const rad = d * Math.PI / 180;
        const tx = 80 + Math.cos(rad) * 48;
        const ty = 80 - Math.sin(rad) * 48;
        const t = document.createElementNS('http://www.w3.org/2000/svg', 'text');
        t.setAttribute('x', tx); t.setAttribute('y', ty);
        t.setAttribute('text-anchor', 'middle');
        t.setAttribute('dominant-baseline', 'central');
        t.setAttribute('font-size', '10'); t.setAttribute('font-weight', '700');
        t.setAttribute('fill', '#656D76'); t.setAttribute('font-family', 'JetBrains Mono, monospace');
        t.textContent = lbl;
        g.appendChild(t);
    });
    updateCompassNeedle();
}

function updateCompassNeedle() {
    const needle = document.getElementById('compassNeedle');
    if (!needle) return;
    // _ctlBearing and SVG both use: 0=right/E, 90=up/N, 180=left/W, 270=down/S
    const rad = _ctlBearing * Math.PI / 180;
    needle.setAttribute('x2', 80 + Math.cos(rad) * 62);
    needle.setAttribute('y2', 80 - Math.sin(rad) * 62);
    document.getElementById('bearingInput').value = _ctlBearing.toFixed(1);
}

function setBearing(deg) {
    _ctlBearing = ((parseFloat(deg) || 0) % 360 + 360) % 360;
    updateCompassNeedle();
}

// Compass drag
(function() {
    let dragging = false;
    document.addEventListener('DOMContentLoaded', () => {
        const svg = document.getElementById('compassSvg');
        if (!svg) return;
        svg.addEventListener('mousedown', e => {
            dragging = true; e.preventDefault();
        });
        document.addEventListener('mousemove', e => {
            if (!dragging) return;
            const rect = svg.getBoundingClientRect();
            const cx = rect.left + rect.width / 2;
            const cy = rect.top + rect.height / 2;
            // Angle from center: 0=right, increasing CCW → convert to bearing (0=E, 90=N)
            const rawDeg = Math.atan2(-(e.clientY - cy), e.clientX - cx) * 180 / Math.PI;
            let deg = ((rawDeg % 360) + 360) % 360;
            // Snap to 15°
            deg = Math.round(deg / 15) * 15;
            setBearing(deg);
        });
        document.addEventListener('mouseup', () => { dragging = false; });
    });
})();

// ── Speed ────────────────────────────────────────────────────────────────

function updateSpeedLabel() {
    const sl = document.getElementById('speedSlider');
    const sv = document.getElementById('speedValue');
    if (sl && sv) { _ctlSpeed = parseFloat(sl.value); sv.textContent = _ctlSpeed.toFixed(1); }
}
// Expose for HTML onclick
window.updateSpeedLabel = updateSpeedLabel;

// ── Grid Map ─────────────────────────────────────────────────────────────

function updateControlMap() {
    const canvas = document.getElementById('controlMap');
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    const W = canvas.width, H = canvas.height;
    ctx.clearRect(0, 0, W, H);
    // Resize canvas to fill container
    const wrap = canvas.parentElement;
    if (wrap) {
        const rw = wrap.clientWidth, rh = wrap.clientHeight;
        if (rw > 0 && rh > 0 && (canvas.width !== rw || canvas.height !== rh)) {
            canvas.width = rw; canvas.height = rh;
            _ctlRoverX = rw / 2; _ctlRoverY = rh / 2;
        }
    }
    const W2 = canvas.width, H2 = canvas.height;
    ctx.clearRect(0, 0, W2, H2);
    // White background
    ctx.fillStyle = '#FFFFFF'; ctx.fillRect(0, 0, W2, H2);
    // Grid lines
    ctx.strokeStyle = '#1F2328'; ctx.lineWidth = 0.5;
    for (let x = 0; x < W2; x += 50) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H2); ctx.stroke(); }
    for (let y = 0; y < H2; y += 50) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W2, y); ctx.stroke(); }
    // Planned path
    if (_waypoints.length > 1) {
        ctx.strokeStyle = '#D29922'; ctx.lineWidth = 1.5; ctx.setLineDash([6, 4]);
        ctx.beginPath();
        let px = _ctlRoverX, py = _ctlRoverY;
        _waypoints.forEach(wp => {
            const rad = wp.bearing * Math.PI / 180;
            const nx = px + Math.cos(rad) * wp.distance;
            const ny = py - Math.sin(rad) * wp.distance;
            ctx.lineTo(nx, ny); px = nx; py = ny;
        });
        ctx.stroke(); ctx.setLineDash([]);
    }
    // Waypoints
    _waypoints.forEach((wp, i) => {
        let px = _ctlRoverX, py = _ctlRoverY;
        for (let j = 0; j <= i; j++) {
            const rad = _waypoints[j].bearing * Math.PI / 180;
            if (j === i) { px += Math.cos(rad) * wp.distance; py -= Math.sin(rad) * wp.distance; }
            else { px += Math.cos(rad) * _waypoints[j].distance; py -= Math.sin(rad) * _waypoints[j].distance; }
        }
        ctx.fillStyle = wp.sent ? '#D0D7DE' : (_ctlPending && i === _waypoints.findIndex(w => !w.sent) ? '#0969DA' : '#D29922');
        ctx.beginPath(); ctx.arc(px, py, 7, 0, Math.PI * 2); ctx.fill();
        ctx.fillStyle = '#fff'; ctx.font = '9px "JetBrains Mono", monospace'; ctx.textAlign = 'center';
        ctx.fillText(i + 1, px, py + 3.5);
    });
    // Rover (triangle pointing right in local coords → rotate by bearing)
    ctx.save(); ctx.translate(_ctlRoverX, _ctlRoverY);
    ctx.rotate(_ctlBearing * Math.PI / 180);
    ctx.fillStyle = '#1d3557'; ctx.strokeStyle = '#0969DA'; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(12, 0); ctx.lineTo(-8, -7); ctx.lineTo(-8, 7); ctx.closePath();
    ctx.fill(); ctx.stroke();
    ctx.restore();
}

// Click on map to add waypoint
(function() {
    document.addEventListener('DOMContentLoaded', () => {
        const map = document.getElementById('controlMap');
        if (!map) return;
        map.addEventListener('click', e => {
            if (_isControlLocked()) return;
            const rect = map.getBoundingClientRect();
            const scaleX = map.width / rect.width;
            const scaleY = map.height / rect.height;
            const mx = (e.clientX - rect.left) * scaleX;
            const my = (e.clientY - rect.top) * scaleY;
            const dx = mx - _ctlRoverX;
            const dy = _ctlRoverY - my; // screen Y inverted: up = positive
            const distance = Math.round(Math.sqrt(dx * dx + dy * dy));
            if (distance < 10) return;
            const rawDeg = Math.atan2(dy, dx) * 180 / Math.PI;
            const bearing = ((Math.round(rawDeg / 15) * 15) % 360 + 360) % 360;
            addWaypoint(bearing, distance);
        });
    });
})();

// ── Waypoints ────────────────────────────────────────────────────────────

function addWaypoint(bearing, distance, speed) {
    if (bearing == null) bearing = _ctlBearing;
    if (distance == null) distance = 100;
    _waypoints.push({ bearing, distance, speed: speed || _ctlSpeed, sent: false });
    updateControlMap();
    updateWaypointList();
}

function removeWaypoint(idx) {
    _waypoints.splice(idx, 1);
    updateControlMap();
    updateWaypointList();
}

function clearWaypoints() {
    _waypoints = [];
    updateControlMap();
    updateWaypointList();
}

function toggleWaypoints() {
    const list = document.getElementById('waypointList');
    const btn = document.getElementById('btnToggleWaypoints');
    if (!list || !btn) return;
    const open = list.style.display !== 'none';
    list.style.display = open ? 'none' : '';
    btn.textContent = open ? 'waypoints ▸' : 'waypoints ▾';
}

function updateWaypointList() {
    const list = document.getElementById('waypointList');
    if (!list) return;
    list.innerHTML = '';
    _waypoints.forEach((wp, i) => {
        const row = document.createElement('div');
        row.className = 'waypoint-row' + (wp.sent ? ' sent' : '');
        row.innerHTML = '<span class="wp-idx">' + (i + 1) + '</span>' +
            '<span class="wp-info">bearing <span>' + wp.bearing + '</span>° &nbsp;dist <span>' + wp.distance + '</span>px &nbsp;spd <span>' + wp.speed.toFixed(1) + '</span></span>' +
            '<button onclick="removeWaypoint(' + i + ')">&times;</button>';
        list.appendChild(row);
    });
}

// ── Send logic ───────────────────────────────────────────────────────────

function sendRoverCmd(cmd) {
    if (_isControlLocked()) { log('Select a target endpoint first'); return; }
    const dst = document.getElementById('controlDstSelect')?.value || '0';
    if (writeChar) {
        send('SEND_NODE:' + dst + ':' + cmd);
    } else if (_serialWriter && _serialMyId) {
        _serialWriter.write('TO:' + dst + ':' + cmd + '\n');
        addMeshLog('-> rover [' + dst + ']: "' + cmd + '"', 'tx');
    } else {
        log('No active transport'); return;
    }
    log('sent: ' + cmd, 'ack-pending');
}

function _isControlLocked() {
    const dst = document.getElementById('controlDstSelect')?.value || '0';
    return dst === '0';
}

function _updateControlLock() {
    const wrap = document.querySelector('.control-map-wrap');
    const overlay = document.getElementById('mapOverlay');
    const locked = _isControlLocked();
    if (wrap) wrap.classList.toggle('locked', locked);
    if (overlay) overlay.querySelector('span').textContent = locked ? 'select an endpoint to begin' : 'click to add waypoint';
}

function sendCurrentBearing() {
    sendRoverCmd('H:' + _ctlBearing.toFixed(1));
}

function sendCurrentSpeed() {
    sendRoverCmd('V:' + _ctlSpeed.toFixed(1));
}

function sendFwd() {
    const amt = parseInt(document.getElementById('fwdAmount')?.value || '500');
    const unit = document.getElementById('fwdUnit')?.value || 'time';
    if (unit === 'dist') {
        const ms = Math.round((amt / (_ctlSpeed * 60)) * 1000);
        sendRoverCmd('F:' + ms);
    } else {
        sendRoverCmd('F:' + amt);
    }
}

function sendBack() {
    const amt = parseInt(document.getElementById('backAmount')?.value || '300');
    // Always time for backward (distance mode uses same translation)
    if (_ctlMoveType === 'dist') {
        const ms = Math.round((amt / (_ctlSpeed * 60)) * 1000);
        sendRoverCmd('B:' + ms);
    } else {
        sendRoverCmd('B:' + amt);
    }
}

function sendNextWaypoint() {
    const idx = _waypoints.findIndex(w => !w.sent);
    if (idx < 0) { log('all waypoints done', 'ack-ok'); return; }
    _executeWaypoint(idx);
}

function sendAllWaypoints() {
    const btn = document.getElementById('btnSendAll');
    if (btn) btn.dataset.auto = '1';
    _executeWaypoint(_waypoints.findIndex(w => !w.sent));
}

function _executeWaypoint(idx) {
    if (idx < 0 || idx >= _waypoints.length) return;
    if (_isControlLocked()) { log('Select a target endpoint first'); return; }
    const wp = _waypoints[idx];
    const dst = document.getElementById('controlDstSelect')?.value || '0';
    // Translate waypoint to commands
    const bearing = wp.bearing;
    const distance = wp.distance;
    const speed = wp.speed || _ctlSpeed;
    // Frames per second estimate, speed in px/frame → px/s
    const pxPerSec = speed * 60;
    const durationMs = Math.round((distance / pxPerSec) * 1000);
    const cmds = [
        'H:' + bearing.toFixed(1),
        'V:' + speed.toFixed(1),
    ];
    if (durationMs > 0) cmds.push('F:' + durationMs);
    _ctlPending = true;
    log('wp ' + (idx + 1) + ': bearing=' + bearing + '° dist=' + distance + 'px → ' + cmds.join(', '), 'ack-pending');
    _sendCmdChain(dst, cmds, 0, () => {
        wp.sent = true;
        _ctlPending = false;
        // Update rover position
        const rad = bearing * Math.PI / 180;
        _ctlRoverX += Math.cos(rad) * distance;
        _ctlRoverY -= Math.sin(rad) * distance;
        updateControlMap();
        updateWaypointList();
        log('wp ' + (idx + 1) + ' done', 'ack-ok');
        // Chain to next unsent
        const next = _waypoints.findIndex(w => !w.sent);
        if (next >= 0 && document.getElementById('btnSendAll')?.dataset.auto === '1') {
            setTimeout(() => _executeWaypoint(next), 200);
        }
    });
}

function _sendCmdChain(dst, cmds, i, done) {
    if (i >= cmds.length) { done(); return; }
    const cmd = cmds[i];
    if (writeChar) {
        send('SEND_NODE:' + dst + ':' + cmd);
    } else if (_serialWriter && _serialMyId) {
        _serialWriter.write('TO:' + dst + ':' + cmd + '\n');
    }
    addMeshLog('-> rover [' + dst + ']: "' + cmd + '"', 'tx');
    // Estimate time for this command + chain
    let waitMs = 300; // default: turn/speed set
    if (cmd.startsWith('F:')) waitMs = parseInt(cmd.slice(2)) + 100;
    if (cmd.startsWith('B:')) waitMs = parseInt(cmd.slice(2)) + 100;
    log('  ' + cmd + ' (wait ' + waitMs + 'ms)', 'ack-pending');
    _ctlAckTimer = setTimeout(() => _sendCmdChain(dst, cmds, i + 1, done), waitMs);
}

function log(msg, cls) {
    const log = document.getElementById('ackLog');
    if (!log) return;
    const div = document.createElement('div');
    div.className = cls || '';
    div.textContent = '[' + new Date().toLocaleTimeString() + '] ' + msg;
    log.appendChild(div);
    log.scrollTop = log.scrollHeight;
    while (log.children.length > 40) log.removeChild(log.firstChild);
}

// Expose to HTML onclick
window.setBearing = setBearing;
window.addWaypoint = addWaypoint;
window.removeWaypoint = removeWaypoint;
window.clearWaypoints = clearWaypoints;
window.sendRoverCmd = sendRoverCmd;
window.sendCurrentBearing = sendCurrentBearing;
window.sendCurrentSpeed = sendCurrentSpeed;
window.sendFwd = sendFwd;
window.sendBack = sendBack;
window.sendNextWaypoint = sendNextWaypoint;
window.sendAllWaypoints = sendAllWaypoints;
window.toggleWaypoints = toggleWaypoints;

// Hook into existing updateMeshDstSelect to also refresh control dest
const _origUpdateMeshDstSelect = updateMeshDstSelect;
updateMeshDstSelect = function() {
    _origUpdateMeshDstSelect();
    updateControlDstSelect();
};

document.addEventListener('DOMContentLoaded', () => {
    meshInit();
    renderRoleButtons();
    updateBoardRoleHints();
    updateFlashButtonLabel();
    _refreshDriveStatus('nrf');
    _refreshDriveStatus('esp32');
    ensureMonitorPlaceholder(
        document.getElementById('serialRawLog'),
        '// raw USB serial output appears here after you connect a board'
    );

    window.addEventListener('resize', () => {
        meshResize({ recenter: true, heat: false });
    });

    if (window.ResizeObserver) {
        const meshViz = document.getElementById('meshViz');
        if (meshViz) {
            const observer = new ResizeObserver(() => meshResize({ recenter: false, heat: false }));
            observer.observe(meshViz);
        }
    }

    // Reconnect when tab becomes visible again (browser may have dropped BLE in background)
    document.addEventListener('visibilitychange', () => {
        if (!document.hidden && device && !device.gatt.connected && !_userDisconnected && !_reconnectTimer) {
            log('tab visible — reconnecting…');
            _attemptReconnect();
        }
    });

    // ── Resize handles ──────────────────────────────────────────────────────
    function initResizeHandle(handleId, axis, getSize, setSize, onResize) {
        const handle = document.getElementById(handleId);
        if (!handle) return;

        let dragging = false;
        let startPos = 0;
        let startSize = 0;

        handle.addEventListener('mousedown', (e) => {
            dragging = true;
            startPos = axis === 'x' ? e.clientX : e.clientY;
            startSize = getSize();
            handle.classList.add('dragging');
            document.body.classList.add(axis === 'x' ? 'resizing-x' : 'resizing-y');
            e.preventDefault();
        });

        document.addEventListener('mousemove', (e) => {
            if (!dragging) return;
            const delta = (axis === 'x' ? e.clientX : e.clientY) - startPos;
            // X: dragging right = larger sidebar. Y: dragging down = smaller log (delta positive → log shrinks)
            const newSize = axis === 'x'
                ? startSize + delta
                : startSize - delta;
            setSize(newSize);
            if (onResize) onResize();
        });

        document.addEventListener('mouseup', () => {
            if (!dragging) return;
            dragging = false;
            handle.classList.remove('dragging');
            document.body.classList.remove('resizing-x', 'resizing-y');
            // Store final size
            try {
                localStorage.setItem('mesh-' + handleId, getSize());
            } catch (_) { /* ignore */ }
        });
    }

    const sidebar = document.querySelector('.glass-sidebar');
    const logPanel = document.getElementById('meshLog');

    initResizeHandle('sidebarResizeHandle', 'x',
        () => sidebar ? sidebar.offsetWidth : 260,
        (w) => {
            if (!sidebar) return;
            const clamped = Math.max(200, Math.min(500, w));
            sidebar.style.width = clamped + 'px';
        },
        () => { if (meshSim) meshResize({ recenter: false, heat: false }); }
    );

    initResizeHandle('logResizeHandle', 'y',
        () => logPanel ? logPanel.offsetHeight : 140,
        (h) => {
            if (!logPanel) return;
            const maxH = window.innerHeight * 0.55;
            const clamped = Math.max(80, Math.min(maxH, h));
            logPanel.style.height = clamped + 'px';
            logPanel.style.maxHeight = 'none';
        },
        () => { if (meshSim) meshResize({ recenter: false, heat: false }); }
    );

    // Restore saved sizes
    try {
        const savedSidebar = localStorage.getItem('mesh-sidebarResizeHandle');
        if (savedSidebar && sidebar) {
            const w = Math.max(200, Math.min(500, parseInt(savedSidebar, 10)));
            sidebar.style.width = w + 'px';
        }
        const savedLog = localStorage.getItem('mesh-logResizeHandle');
        if (savedLog && logPanel) {
            const h = Math.max(80, Math.min(window.innerHeight * 0.55, parseInt(savedLog, 10)));
            logPanel.style.height = h + 'px';
            logPanel.style.maxHeight = 'none';
        }
    } catch (_) { /* ignore */ }

    // ── Control tab initialisation ────────────────────────────────────────
    if (typeof initControlTab === 'function') initControlTab();
});
