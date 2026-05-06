/* ═══════════════════════════════════════════════════════════
   LORA COMMAND SYSTEM — rover actions + parameterised commands
   ═══════════════════════════════════════════════════════════ */
const ACTION = {
  FORWARD:    'FORWARD',
  BACKWARD:   'BACKWARD',
  TURN_LEFT:  'TURN_LEFT',
  TURN_RIGHT: 'TURN_RIGHT',
  STOP:       'STOP',
  SPEED_UP:   'SPEED_UP',
  SPEED_DOWN: 'SPEED_DOWN',
  SET_HEADING:'SET_HEADING',
  SET_SPEED:  'SET_SPEED',
  FWD_MS:     'FWD_MS',
  BACK_MS:    'BACK_MS',
  MOVE_DIST:  'MOVE_DIST',
  REV_DIST:   'REV_DIST',
};

// Simple commands: payload maps directly to action
const SIMPLE_MAP = {
  "F": "FORWARD", "B": "BACKWARD", "L": "TURN_LEFT", "R": "TURN_RIGHT",
  "S": "STOP", "+": "SPEED_UP", "-": "SPEED_DOWN",
  "FWRD": "FORWARD", "BACK": "BACKWARD", "LEFT": "TURN_LEFT",
  "RGHT": "TURN_RIGHT", "STOP": "STOP",
  "FORWARD": "FORWARD", "BACKWARD": "BACKWARD",
  "TURN_LEFT": "TURN_LEFT", "TURN_RIGHT": "TURN_RIGHT"
};

// Parameterised command prefix → action + param parser
// Format: PREFIX:NUMBER  e.g. H:90  V:3.0  F:500  B:300
const PARAM_MAP = {
  "H:": { action: "SET_HEADING", parse: v => parseFloat(v) },
  "V:": { action: "SET_SPEED",   parse: v => parseFloat(v) },
  "F:": { action: "FWD_MS",      parse: v => Math.max(0, parseInt(v)) },
  "B:": { action: "BACK_MS",     parse: v => Math.max(0, parseInt(v)) },
  "HEADING:": { action: "SET_HEADING", parse: v => parseFloat(v) },
  "SPEED:":   { action: "SET_SPEED",   parse: v => parseFloat(v) },
  "FWD:":     { action: "FWD_MS",      parse: v => Math.max(0, parseInt(v)) },
  "BACK:":    { action: "BACK_MS",     parse: v => Math.max(0, parseInt(v)) },
  "MOVE:":    { action: "MOVE_DIST",   parse: v => Math.max(0, parseFloat(v)) },
  "REV:":     { action: "REV_DIST",    parse: v => Math.max(0, parseFloat(v)) },
};

function normalizeLine(raw) {
  return String(raw || '')
    .replace(/^\[\s*\d+(?:\.\d+)?\]\s*/g, '')
    .trim();
}

function wrapCoord(value, limit) {
  if (!Number.isFinite(value) || !Number.isFinite(limit) || limit <= 0) return value;
  return ((value % limit) + limit) % limit;
}

function isIgnorableDiagnosticLine(raw) {
  const line = normalizeLine(raw).toUpperCase();
  if (!line) return true;
  return (
    line.startsWith('T:') ||
    line.startsWith('O:') ||
    line.startsWith('WELCOME:') ||
    line.startsWith('TX WELCOME ') ||
    line.startsWith('ACK:CTRL:') ||
    line.startsWith('ERROR:CTRL:') ||
    line.startsWith('TX_H ') ||
    line.startsWith('TX R ') ||
    line.startsWith('TX T ') ||
    line.startsWith('TX_FAIL ') ||
    line.startsWith('RX_H ') ||
    line.startsWith('RX R ') ||
    line.startsWith('RX T ') ||
    line.startsWith('MODE ') ||
    line.startsWith('EXPIRED ') ||
    line.startsWith('TOPO_EDGE:') ||
    line.startsWith('MESH_TOPOLOGY:') ||
    line.startsWith('NEIGHBOR:') ||
    line.startsWith('ROUTE:') ||
    line.startsWith('RADIO TX ERR:') ||
    line.startsWith('RECONNECT:') ||
    line.startsWith('LOCAL COMMAND UNSUPPORTED ') ||
    /^NODE\s+\d+\s+ROLE=/.test(line)
  );
}

function extractLoraPayload(raw) {
  const line = normalizeLine(raw);
  let m = line.match(/^SIM:CMD:([^:]+):(.*)$/i);
  if (m) return { payload: m[2].trim().toUpperCase(), ctrlId: m[1].trim() };
  m = line.match(/^CTRL:([^:]+):(.*)$/i);
  if (m) return { payload: m[2].trim().toUpperCase(), ctrlId: m[1].trim() };
  m = line.match(/DELIVER.*'([^']*)'/i);
  if (m) return { payload: m[1].trim().toUpperCase(), ctrlId: null };
  m = line.match(/RX\s+D\s+.*'([^']*)'/i);
  if (m) return { payload: m[1].trim().toUpperCase(), ctrlId: null };
  m = line.match(/TX_D\s+N\d+(?:→N\d+)*\s+mid=\d+\s+'([^']*)'/i);
  if (m) return { payload: m[1].trim().toUpperCase(), ctrlId: null };
  m = line.match(/TX\s+D\s+.*'([^']*)'/i);
  if (m) return { payload: m[1].trim().toUpperCase(), ctrlId: null };
  m = line.match(/^MESH_RX:(.*)$/);
  if (m) {
    const parts = m[1].split('|');
    if (parts.length >= 7) return { payload: parts.slice(6).join('|').trim().toUpperCase(), ctrlId: null };
  }
  if (line.startsWith('D:')) {
    const parts = line.split(':');
    if (parts.length >= 7) return { payload: parts.slice(6).join(':').trim().toUpperCase(), ctrlId: null };
  }
  return null;
}

function resolveLoraAction(raw) {
  const extracted = extractLoraPayload(raw);
  let payload = extracted ? extracted.payload : normalizeLine(raw);
  if (!payload) return null;
  let upper = payload.trim().toUpperCase();
  if (!extracted && isIgnorableDiagnosticLine(raw)) return null;
  if (extracted) {
    if (!upper.startsWith('ROV:')) return { ignored: true };
    payload = payload.slice(4);
    upper = upper.slice(4);
  }
  if (upper.startsWith('ACK:CTRL:') || upper.startsWith('ERROR:CTRL:')) return null;
  // Simple command lookup
  if (SIMPLE_MAP[upper]) return { action: SIMPLE_MAP[upper], payload: upper, ctrlId: extracted ? extracted.ctrlId : null };
  // Parameterised command: H:90  V:3.0  F:500  B:300  HEADING:90  etc.
  for (const [prefix, def] of Object.entries(PARAM_MAP)) {
    if (upper.startsWith(prefix)) {
      const val = upper.slice(prefix.length);
      const param = def.parse(val);
      if (!isNaN(param)) return { action: def.action, param, payload: upper, ctrlId: extracted ? extracted.ctrlId : null };
    }
  }
  return { payload: upper, ctrlId: extracted ? extracted.ctrlId : null };
}

/* ── Robot ─────────────────────────────────────────────────── */
const canvas = document.getElementById('canvas');
const ctx    = canvas.getContext('2d');
const W = canvas.width, H = canvas.height;

const BASE_SPEED  = 2.5;
const TURN_RATE   = 0.035;
const SPEED_STEP  = 0.5;
const SPEED_MIN   = 0.5;
const SPEED_MAX   = 6;
const TRAIL_MAX   = 400;
const SIM_BASE_FPS = 60;

const rover = {
  x: W / 2, y: H / 2,
  angle: -Math.PI / 2,
  speed: BASE_SPEED,
  state: ACTION.STOP,
  trail: [],
  wfl: 0, wfr: 0, wbl: 0, wbr: 0,
};

function roverReset() {
  rover.x = W / 2; rover.y = H / 2;
  rover.angle = -Math.PI / 2;
  rover.speed = BASE_SPEED;
  rover.state = ACTION.STOP;
  rover.trail = [];
  rover.wfl = rover.wfr = rover.wbl = rover.wbr = 0;
}

let _timedActionEnd = 0;
let _timedActionState = null;
let _timedActionRemainingMs = 0;
let _distanceActionState = null;
let _distanceRemainingPx = 0;
let _pendingCtrlDoneId = null;

async function _flushPendingCtrlDone() {
  if (!_pendingCtrlDoneId) return;
  const ctrlId = _pendingCtrlDoneId;
  _pendingCtrlDoneId = null;
  await sendSimReply('SIM:ACK:' + ctrlId);
}

function applyAction(action, param) {
  if (!action) return;
  clearTimeout(loraTimer);
  // Timed moves manage their own stop; every other action clears any
  // leftover _timedActionEnd so it can't kill the rover mid-move.
  if (action !== ACTION.FWD_MS && action !== ACTION.BACK_MS) {
    _timedActionEnd = 0;
    _timedActionState = null;
    _timedActionRemainingMs = 0;
    if (action !== ACTION.MOVE_DIST && action !== ACTION.REV_DIST) {
      _distanceActionState = null;
      _distanceRemainingPx = 0;
    }
    rover.state = action;
  }
  if (action === ACTION.SPEED_UP)   rover.speed = Math.min(rover.speed + SPEED_STEP, SPEED_MAX);
  if (action === ACTION.SPEED_DOWN) rover.speed = Math.max(rover.speed - SPEED_STEP, SPEED_MIN);
  if (action === ACTION.SET_HEADING && param != null) {
    // Control/dashboard bearings use compass convention:
    // 0=N, 90=E, 180=S, 270=W.
    // The canvas physics uses radians where 0=E and -90deg=N.
    rover.angle = (param - 90) * Math.PI / 180;
  }
  if (action === ACTION.SET_SPEED   && param != null) rover.speed = Math.max(SPEED_MIN, Math.min(SPEED_MAX, param));
  if (action === ACTION.FWD_MS  && param > 0) {
    _timedActionEnd = Date.now() + param;
    _timedActionState = ACTION.FORWARD;
    _timedActionRemainingMs = param;
    rover.state = ACTION.FORWARD;
    console.warn('FWD_MS start dur=' + param + 'ms end=' + _timedActionEnd + ' state=' + rover.state);
  }
  if (action === ACTION.BACK_MS && param > 0) {
    _timedActionEnd = Date.now() + param;
    _timedActionState = ACTION.BACKWARD;
    _timedActionRemainingMs = param;
    rover.state = ACTION.BACKWARD;
    console.warn('BACK_MS start dur=' + param + 'ms end=' + _timedActionEnd + ' state=' + rover.state);
  }
  if (action === ACTION.MOVE_DIST && param > 0) {
    _timedActionEnd = 0;
    _timedActionState = null;
    _timedActionRemainingMs = 0;
    _distanceActionState = ACTION.FORWARD;
    _distanceRemainingPx = param;
    rover.state = ACTION.FORWARD;
  }
  if (action === ACTION.REV_DIST && param > 0) {
    _timedActionEnd = 0;
    _timedActionState = null;
    _timedActionRemainingMs = 0;
    _distanceActionState = ACTION.BACKWARD;
    _distanceRemainingPx = param;
    rover.state = ACTION.BACKWARD;
  }
}

function releaseAction(action) {
  if (rover.state === action) rover.state = ACTION.STOP;
}

const HOLD = new Set([ACTION.FORWARD, ACTION.BACKWARD, ACTION.TURN_LEFT, ACTION.TURN_RIGHT]);

function update(dtMs = 1000 / SIM_BASE_FPS) {
  const dtScale = Math.max(0, dtMs) / (1000 / SIM_BASE_FPS);
  let moveScale = dtScale;
  let turnScale = dtScale;
  let effectiveState = rover.state;
  if (_timedActionState === ACTION.FORWARD || _timedActionState === ACTION.BACKWARD) {
    const activeMs = Math.max(0, Math.min(dtMs, _timedActionRemainingMs));
    moveScale = activeMs / (1000 / SIM_BASE_FPS);
    effectiveState = rover.state;
    _timedActionRemainingMs = Math.max(0, _timedActionRemainingMs - dtMs);
    if (_timedActionRemainingMs <= 0) {
      _timedActionEnd = 0;
      _timedActionState = null;
    }
  }
  const nominalMovePx = rover.speed * moveScale;
  let movePx = nominalMovePx;
  if (_distanceActionState === ACTION.FORWARD || _distanceActionState === ACTION.BACKWARD) {
    effectiveState = _distanceActionState;
    movePx = Math.max(0, Math.min(nominalMovePx, _distanceRemainingPx));
    _distanceRemainingPx = Math.max(0, _distanceRemainingPx - movePx);
  }
  let moved = false;
  switch (effectiveState) {
    case ACTION.FORWARD:
      rover.x += Math.cos(rover.angle) * movePx;
      rover.y += Math.sin(rover.angle) * movePx;
      moved = true; break;
    case ACTION.BACKWARD:
      rover.x -= Math.cos(rover.angle) * movePx;
      rover.y -= Math.sin(rover.angle) * movePx;
      moved = true; break;
    case ACTION.TURN_LEFT:  rover.angle -= TURN_RATE * turnScale; break;
    case ACTION.TURN_RIGHT: rover.angle += TURN_RATE * turnScale; break;
  }

  rover.x = wrapCoord(rover.x, W);
  rover.y = wrapCoord(rover.y, H);

  const s = (rover.speed / BASE_SPEED) * 0.08 * moveScale;
  if (moved) {
    const d = rover.state === ACTION.BACKWARD ? -s : s;
    rover.wfl += d; rover.wfr += d; rover.wbl += d; rover.wbr += d;
  }
  if (effectiveState === ACTION.TURN_LEFT)  { rover.wfl -= 0.05 * dtScale; rover.wbl -= 0.05 * dtScale; rover.wfr += 0.05 * dtScale; rover.wbr += 0.05 * dtScale; }
  if (effectiveState === ACTION.TURN_RIGHT) { rover.wfl += 0.05 * dtScale; rover.wbl += 0.05 * dtScale; rover.wfr -= 0.05 * dtScale; rover.wbr -= 0.05 * dtScale; }

  if (moved) {
    rover.trail.push({ x: rover.x, y: rover.y });
    if (rover.trail.length > TRAIL_MAX) rover.trail.shift();
  }
  if (_distanceActionState && _distanceRemainingPx <= 0) {
    _distanceActionState = null;
    rover.state = ACTION.STOP;
    void _flushPendingCtrlDone();
  }
  if (!_timedActionState && (rover.state === ACTION.FORWARD || rover.state === ACTION.BACKWARD)) {
    if (!_distanceActionState) rover.state = ACTION.STOP;
  }
  if (!_timedActionState && !_distanceActionState && _pendingCtrlDoneId) {
    void _flushPendingCtrlDone();
  }
}

function roundRect(x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.lineTo(x + w - r, y); ctx.quadraticCurveTo(x + w, y, x + w, y + r);
  ctx.lineTo(x + w, y + h - r); ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
  ctx.lineTo(x + r, y + h); ctx.quadraticCurveTo(x, y + h, x, y + h - r);
  ctx.lineTo(x, y + r); ctx.quadraticCurveTo(x, y, x + r, y);
  ctx.closePath();
}

function drawWheel(x, y, spin) {
  const WW = 8, WH = 15;
  ctx.save();
  ctx.translate(x, y);
  roundRect(-WW/2, -WH/2, WW, WH, 2);
  ctx.fillStyle = '#1a1a2e'; ctx.fill();
  ctx.strokeStyle = '#444'; ctx.lineWidth = 1; ctx.stroke();
  ctx.strokeStyle = '#2a2a4e'; ctx.lineWidth = 1;
  for (let i = 0; i < 5; i++) {
    const ty = -WH/2 + (((i / 5) + spin) % 1) * WH;
    ctx.beginPath(); ctx.moveTo(-WW/2 + 1, ty); ctx.lineTo(WW/2 - 1, ty); ctx.stroke();
  }
  ctx.restore();
}

function drawRover() {
  const BW = 38, BH = 30;
  const t = Date.now() / 500;

  roundRect(-BW/2, -BH/2, BW, BH, 5);
  ctx.fillStyle = '#1d3557'; ctx.fill();
  ctx.strokeStyle = '#457b9d'; ctx.lineWidth = 1.5; ctx.stroke();

  ctx.strokeStyle = '#2a5580'; ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(-BW/2 + 6, -BH/2 + 4); ctx.lineTo(BW/2 - 8, -BH/2 + 4); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(-BW/2 + 6,  BH/2 - 4); ctx.lineTo(BW/2 - 8,  BH/2 - 4); ctx.stroke();

  ctx.beginPath(); ctx.arc(BW/2 - 7, 0, 6, 0, Math.PI * 2);
  ctx.fillStyle = '#0a0a1a'; ctx.fill();
  ctx.strokeStyle = '#00e5ff'; ctx.lineWidth = 1.5; ctx.stroke();
  ctx.beginPath(); ctx.arc(BW/2 - 7, 0, 3, 0, Math.PI * 2);
  ctx.fillStyle = '#00b4d8'; ctx.fill();

  ctx.strokeStyle = '#aaa'; ctx.lineWidth = 1.5;
  ctx.beginPath(); ctx.moveTo(-BW/2 + 5, -BH/2); ctx.lineTo(-BW/2 + 5, -BH/2 - 12); ctx.stroke();
  ctx.beginPath(); ctx.arc(-BW/2 + 5, -BH/2 - 13, 2.5, 0, Math.PI * 2);
  ctx.fillStyle = rover.state !== ACTION.STOP ? '#ff6b35' : '#555'; ctx.fill();

  if (rover.state !== ACTION.STOP) {
    const ax = -BW/2 + 5, ay = -BH/2 - 13;
    for (let r = 0; r < 3; r++) {
      const phase = ((t + r * 0.33) % 1);
      const radius = 8 + phase * 22;
      const alpha  = (1 - phase) * 0.6;
      ctx.beginPath(); ctx.arc(ax, ay, radius, -Math.PI * 0.8, -Math.PI * 0.2);
      ctx.strokeStyle = `rgba(255,107,53,${alpha.toFixed(2)})`;
      ctx.lineWidth = 1.5; ctx.stroke();
    }
  }

  ctx.strokeStyle = 'rgba(255,255,255,0.35)'; ctx.lineWidth = 1.5;
  ctx.beginPath(); ctx.moveTo(-4, 0); ctx.lineTo(BW/2 - 13, 0); ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(BW/2 - 13, 0); ctx.lineTo(BW/2 - 19, -4);
  ctx.moveTo(BW/2 - 13, 0); ctx.lineTo(BW/2 - 19,  4);
  ctx.stroke();

  drawWheel(-BW/2,  -BH/2 - 1, rover.wfl);
  drawWheel( BW/2,  -BH/2 - 1, rover.wfr);
  drawWheel(-BW/2,   BH/2 - 7, rover.wbl);
  drawWheel( BW/2,   BH/2 - 7, rover.wbr);
}

function draw() {
  ctx.fillStyle = '#0d1117';
  ctx.fillRect(0, 0, W, H);
  ctx.strokeStyle = '#1e2733'; ctx.lineWidth = 1;
  for (let x = 0; x <= W; x += 40) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke(); }
  for (let y = 0; y <= H; y += 40) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke(); }

  if (rover.trail.length > 1) {
    ctx.beginPath();
    ctx.moveTo(rover.trail[0].x, rover.trail[0].y);
    for (let i = 1; i < rover.trail.length; i++) ctx.lineTo(rover.trail[i].x, rover.trail[i].y);
    ctx.strokeStyle = 'rgba(0,180,130,0.3)'; ctx.lineWidth = 2; ctx.stroke();
  }

  ctx.save();
  ctx.translate(rover.x, rover.y);
  ctx.rotate(rover.angle);
  drawRover();
  ctx.restore();

  const barW = 120, barH = 8;
  const bx = W - barW - 12, by = H - 22;
  ctx.fillStyle = '#161b22';
  roundRect(bx, by, barW, barH, 4); ctx.fill();
  const fill = ((rover.speed - SPEED_MIN) / (SPEED_MAX - SPEED_MIN)) * barW;
  ctx.fillStyle = rover.speed > 4 ? '#f85149' : rover.speed > 2 ? '#d29922' : '#3fb950';
  roundRect(bx, by, fill, barH, 4); ctx.fill();
  ctx.fillStyle = '#8b949e'; ctx.font = '9px monospace';
  ctx.fillText(`SPD ${rover.speed.toFixed(1)}`, bx, by - 4);

  // Timed-move countdown indicator
  if (_timedActionEnd && _timedActionState) {
    const remaining = Math.max(0, _timedActionEnd - Date.now());
    const durBarW = 80, durBarH = 6;
    const dx = W - durBarW - 12, dy = H - 36;
    ctx.fillStyle = '#161b22';
    roundRect(dx, dy, durBarW, durBarH, 3); ctx.fill();
    // Estimate total duration from the fade ratio (approximate)
    const pct = Math.min(1, remaining / 500);  // normalized to typical 500ms
    ctx.fillStyle = _timedActionState === ACTION.FORWARD ? '#3fb950' : '#d29922';
    roundRect(dx, dy, durBarW * pct, durBarH, 3); ctx.fill();
    ctx.fillStyle = '#d29922'; ctx.font = '8px monospace';
    ctx.fillText(_timedActionState === ACTION.FORWARD ? 'FWD' : 'BACK', dx, dy - 3);
    ctx.fillText(Math.round(remaining) + 'ms', dx + 30, dy - 3);
  }
}

/* ── Game loop ─────────────────────────────────────────────── */
let _lastFrameTs = null;
function loop(ts) {
  const now = Number.isFinite(ts) ? ts : performance.now();
  const dtMs = _lastFrameTs == null ? (1000 / SIM_BASE_FPS) : Math.min(100, Math.max(0, now - _lastFrameTs));
  _lastFrameTs = now;
  update(dtMs);
  draw();
  updateHUD();
  requestAnimationFrame(loop);
}

function updateHUD() {
  document.getElementById('st-action').textContent = rover.state;
  document.getElementById('st-speed').textContent  = rover.speed.toFixed(1);
  document.getElementById('st-x').textContent      = Math.round(rover.x);
  document.getElementById('st-y').textContent      = Math.round(rover.y);
  const compassDeg = ((((rover.angle * 180 / Math.PI) + 90) % 360) + 360) % 360;
  document.getElementById('st-angle').textContent  = Math.round(compassDeg) + '°';
}

/* ── Keyboard ──────────────────────────────────────────────── */
const KB_ACTION = {
  KeyW: ACTION.FORWARD,    ArrowUp:    ACTION.FORWARD,
  KeyS: ACTION.BACKWARD,   ArrowDown:  ACTION.BACKWARD,
  KeyA: ACTION.TURN_LEFT,  ArrowLeft:  ACTION.TURN_LEFT,
  KeyD: ACTION.TURN_RIGHT, ArrowRight: ACTION.TURN_RIGHT,
  Space: ACTION.STOP,
  Equal: ACTION.SPEED_UP,      NumpadAdd:      ACTION.SPEED_UP,
  Minus: ACTION.SPEED_DOWN,    NumpadSubtract: ACTION.SPEED_DOWN,
};

const KB_EL = {
  KeyW: 'key-w',   ArrowUp:    'key-w',
  KeyS: 'key-s',   ArrowDown:  'key-s',
  KeyA: 'key-a',   ArrowLeft:  'key-a',
  KeyD: 'key-d',   ArrowRight: 'key-d',
  Space: 'key-space',
};

let loraActive = false, loraTimer = null;
let source = 'KB';
let _lastCmdKey = '';  // dedup: avoid double-processing RX D + DELIVER for same packet
let _dedupTimer = null;

function setSource(s) { source = s; document.getElementById('st-source').textContent = s; }

[window, canvas].forEach(el => {
  el.addEventListener('keydown', e => {
    if (e.code === 'KeyR') { roverReset(); return; }
    const action = KB_ACTION[e.code];
    if (!action || e.repeat) return;
    e.preventDefault();
    if (loraActive) return;
    setSource('KB');
    applyAction(action);
    const elId = KB_EL[e.code];
    if (elId) document.getElementById(elId)?.classList.add('active');
  });

  el.addEventListener('keyup', e => {
    const action = KB_ACTION[e.code];
    if (!action) return;
    if (!loraActive && HOLD.has(action)) releaseAction(action);
    const elId = KB_EL[e.code];
    if (elId) document.getElementById(elId)?.classList.remove('active');
  });
});

canvas.addEventListener('click', () => canvas.focus());
canvas.focus();

/* ── LoRa / Serial ─────────────────────────────────────────── */
const logEl = document.getElementById('serial-log');
const eventEl = document.getElementById('event-log');
function serialLog(msg, color) {
  const line = document.createElement('div');
  line.textContent = msg;
  if (color) line.style.color = color;
  logEl.appendChild(line);
  if (logEl.children.length > 80) logEl.removeChild(logEl.firstChild);
  logEl.scrollTop = logEl.scrollHeight;
}

function eventLog(msg, color) {
  if (!eventEl) return;
  const line = document.createElement('div');
  line.textContent = msg;
  if (color) line.style.color = color;
  eventEl.appendChild(line);
  if (eventEl.children.length > 80) eventEl.removeChild(eventEl.firstChild);
  eventEl.scrollTop = eventEl.scrollHeight;
}

function handleLoraAction(result, rawLine) {
  if (!result || !result.action) return;
  // Dedup: same command from RX D + DELIVER lines for the same packet
  // arrives on adjacent serial lines — process only once per distinct command.
  const cmdKey = result.action + (result.param != null ? ':' + result.param : '');
  if (cmdKey === _lastCmdKey) return;
  _lastCmdKey = cmdKey;
  // Auto-clear dedup after 2s so repeated manual commands still work
  clearTimeout(_dedupTimer);
  _dedupTimer = setTimeout(() => { _lastCmdKey = ''; }, 2000);

  setSource('LORA');
  loraActive = true;
  applyAction(result.action, result.param);
  if (result.ctrlId) {
    if (result.action === ACTION.MOVE_DIST || result.action === ACTION.REV_DIST ||
        result.action === ACTION.FWD_MS || result.action === ACTION.BACK_MS) {
      _pendingCtrlDoneId = result.ctrlId;
    } else {
      void sendSimReply('SIM:ACK:' + result.ctrlId);
    }
  }
  // Timed moves (FWD_MS, BACK_MS) have built-in stop — don't override
  if (result.action === ACTION.FWD_MS || result.action === ACTION.BACK_MS) {
    loraActive = false;  // keyboard returns after timed move completes
    return;
  }
  if (HOLD.has(result.action)) {
    loraTimer = setTimeout(() => {
      loraActive = false;
      applyAction(ACTION.STOP);
      setSource('KB');
    }, 1000);
  } else {
    loraActive = false;
  }
}

class LineTransformer {
  constructor() { this.buf = ''; }
  transform(chunk, ctrl) {
    this.buf += chunk;
    const lines = this.buf.split('\n');
    this.buf = lines.pop();
    lines.forEach(l => ctrl.enqueue(l));
  }
  flush(ctrl) { if (this.buf) ctrl.enqueue(this.buf); }
}

let serialPort = null, serialReader = null, serialActive = false, serialWriter = null;

async function sendSimReply(text) {
  if (!serialWriter || !text) return;
  try { await serialWriter.write(String(text) + '\n'); } catch (_) {}
}

async function serialConnect() {
  if (!('serial' in navigator)) { serialLog('Web Serial not supported (use Chrome/Edge)', '#f85149'); return; }
  try {
    serialPort = await navigator.serial.requestPort();
    await serialPort.open({ baudRate: 115200 });
    serialActive = true;
    serialLog('Connected at 115200 baud', '#3fb950');
    document.getElementById('btn-connect').disabled    = true;
    document.getElementById('btn-disconnect').disabled = false;

    const encoder = new TextEncoderStream();
    encoder.readable.pipeTo(serialPort.writable);
    serialWriter = encoder.writable.getWriter();

    const decoder = new TextDecoderStream();
    serialPort.readable.pipeTo(decoder.writable);
    const lineStream = decoder.readable.pipeThrough(new TransformStream(new LineTransformer()));
    serialReader = lineStream.getReader();

    while (serialActive) {
      const { value, done } = await serialReader.read();
      if (done) break;
      const raw = value.trim();
      if (!raw) continue;
      const normalized = normalizeLine(raw);
      serialLog(`RX: ${normalized}`, '#58a6ff');
      const result = resolveLoraAction(normalized);
        if (result && result.ignored) {
          continue;
        } else if (result && result.action) {
        const label = result.param != null ? result.action + '(' + result.param + ')' : result.action;
        serialLog('→ ' + label, '#ff6b35');
        eventLog(`payload="${result.payload}" → ${label}`, '#ff6b35');
        try { handleLoraAction(result, normalized); } catch(e) { serialLog('Error: ' + e.message, '#f85149'); }
      } else if (result && result.payload) {
        serialLog(`→ unknown`, '#8b949e');
        eventLog(`payload="${result.payload}" → unknown`, '#d29922');
      } else {
        if (isIgnorableDiagnosticLine(normalized)) continue;
        serialLog(`→ unknown`, '#8b949e');
        if (/TX_D|RX\s+D|DELIVER|MESH_RX:/i.test(normalized)) {
          eventLog(`unparsed: ${normalized}`, '#f85149');
        }
      }
    }
  } catch (e) {
    serialLog(`Error: ${e.message}`, '#f85149');
    document.getElementById('btn-connect').disabled    = false;
    document.getElementById('btn-disconnect').disabled = true;
  }
}

async function serialDisconnect() {
  serialActive = false;
  if (serialReader) { try { await serialReader.cancel(); } catch(_){} }
  if (serialWriter) { try { await serialWriter.close(); } catch(_){} }
  if (serialPort)   { try { await serialPort.close();   } catch(_){} }
  serialWriter = null;
  loraActive = false; setSource('KB');
  serialLog('Disconnected', '#8b949e');
  document.getElementById('btn-connect').disabled    = false;
  document.getElementById('btn-disconnect').disabled = true;
}

document.getElementById('btn-connect').addEventListener('click', serialConnect);
document.getElementById('btn-disconnect').addEventListener('click', serialDisconnect);
document.getElementById('btn-reset').addEventListener('click', roverReset);

/* ── Start ─────────────────────────────────────────────────── */
loop();
