'use strict';
const $ = (id) => document.getElementById(id);
const state = {scenarios: [], runs: [], run: null, cursor: 0, playing: false, busy: false,
  selectedScenario: 'long-range', sensorFilter: 'all', eventFilter: 'all', lastFrame: 0, loadVersion: 0};
const colors = ['#bce88b', '#82c7d2', '#d6ace9', '#f1c17a'];
const escapeHtml = (value) => String(value).replace(/[&<>"']/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const seconds = (ms) => (ms / 1000).toFixed(2) + ' s';
const distance = (value) => value == null ? '—' : value >= 1000 ? (value / 1000).toFixed(2) + ' km' : value.toFixed(2) + ' m';
const eventLabel = (value) => value.replaceAll('_', ' ');
const eventClass = (type) => type === 'ALERT_STARTED' ? 'alert' : ['ALERT_CLEARED','SENSOR_RECOVERED'].includes(type) ? 'clear' : ['SENSOR_ERROR','SENSOR_MISSING','INPUT_REJECTED'].includes(type) ? 'issue' : '';
function error(message = '') { $('error').textContent = message; $('error').hidden = !message; }
async function api(path, options = {}) {
  const response = await fetch(path, {...options, signal: AbortSignal.timeout(15000)});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'Request failed');
  return result;
}
function scenario() { return state.scenarios.find((item) => item.id === state.selectedScenario); }
function renderScenarioConfig() {
  const selected = scenario();
  if (!selected) return;
  const config = selected.config;
  $('scenario-config').innerHTML = `<dt>Monitoring zone</dt><dd>&lt; ${distance(config.zone_m)}</dd><dt>Alert duration</dt><dd>${seconds(config.required_duration_ms)}</dd><dt>Missing after</dt><dd>${seconds(config.missing_after_ms)}</dd>`;
  $('run').disabled = state.busy;
}
function renderScenarios() {
  $('scenarios').innerHTML = state.scenarios.map((item) => `<label class="scenario-option"><input type="radio" name="scenario" value="${escapeHtml(item.id)}" ${item.id === state.selectedScenario ? 'checked' : ''}><span>${escapeHtml(item.title)}<small>${item.id === 'long-range' ? '6 km zone · North + South' : '1 m zone · Front + Rear'}</small></span></label>`).join('');
  $('scenarios').querySelectorAll('input').forEach((input) => input.addEventListener('change', () => {
    state.selectedScenario = input.value;
    renderScenarioConfig();
  }));
  renderScenarioConfig();
}
function renderSessions() {
  $('session-count').textContent = state.runs.length;
  $('sessions').innerHTML = state.runs.length ? state.runs.map((run) => {
    const when = new Date(run.created_at).toLocaleString([], {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'});
    return `<button class="session-button ${run.id === state.run?.id ? 'selected' : ''}" data-run="${run.id}" aria-label="Open ${escapeHtml(run.title)} session ${run.id.slice(0,6)}"><span class="session-marker">◷</span><span>${escapeHtml(run.title)}<small>${escapeHtml(when)} · ${run.id.slice(0,6)}</small></span></button>`;
  }).join('') : '<p class="muted">No sessions yet. Run a scenario to save your first one.</p>';
  $('sessions').querySelectorAll('button').forEach((button) => button.addEventListener('click', () => loadRun(button.dataset.run)));
}
function getSnapshot() {
  const sensors = new Map();
  if (!state.run) return sensors;
  for (const event of state.run.events) {
    if (event.timestamp_ms > state.cursor || event.event === 'INPUT_REJECTED') continue;
    const previous = sensors.get(event.sensor_id);
    sensors.set(event.sensor_id, {...event,
      lastDistance: event.distance_m != null ? event.distance_m : previous?.lastDistance ?? null,
      lastReadingMs: event.distance_raw !== '' ? event.timestamp_ms : previous?.lastReadingMs ?? null});
  }
  // Playback can stop between recorded events. Never present an old sample as current.
  // This changes display freshness only; alerts and health transitions stay engine-owned.
  for (const sensor of sensors.values()) {
    sensor.stale = sensor.lastReadingMs != null &&
      state.cursor - sensor.lastReadingMs > state.run.config.max_sample_gap_ms;
    if (sensor.stale) sensor.zone = 'UNKNOWN';
  }
  return sensors;
}
function sensorIds() { return state.run ? [...new Set(state.run.events.map((event) => event.sensor_id))] : []; }
function renderSensors(snapshot) {
  $('sensor-total').textContent = snapshot.size;
  const allIds = sensorIds();
  $('sensors').innerHTML = snapshot.size ? [...snapshot].map(([id, event]) => {
    const colorClass = "color-" + (allIds.indexOf(id) % colors.length);
    const fresh = event.health === 'HEALTHY' && event.validity === 'VALID' && !event.stale;
    const label = event.health === 'HEALTHY' && event.stale ? 'STALE' : event.health;
    return `<button class="sensor-card ${state.sensorFilter === id ? 'selected' : ''}" data-sensor="${escapeHtml(id)}" aria-label="Filter events for ${escapeHtml(id)}"><span class="sensor-name"><span class="sensor-icon ${colorClass}">◈</span>${escapeHtml(id)}<span class="health-label health-${label.toLowerCase()}">${escapeHtml(label)}</span></span><span class="sensor-meta"><span>ZONE ${escapeHtml(event.zone)}</span><span class="${event.alert_active ? 'alert-on' : ''}">ALERT ${event.alert_active ? 'ACTIVE' : 'CLEAR'}</span></span><span class="sensor-distance">${distance(event.lastDistance)}<small>${fresh ? 'LATEST MEASUREMENT' : 'LAST READING · NOT CURRENT'}</small></span></button>`;
  }).join('') : '<div class="empty-sensors">No sensor observations at this playback position.</div>';
  $('sensors').querySelectorAll('button').forEach((button) => button.addEventListener('click', () => {
    state.sensorFilter = state.sensorFilter === button.dataset.sensor ? 'all' : button.dataset.sensor;
    $('sensor-filter').value = state.sensorFilter;
    render();
  }));
}
function renderChart() {
  if (!state.run) return;
  const width = Math.max(300, $('chart').clientWidth - 28);
  const height = 250, left = 54, right = 20, top = 20, bottom = 30;
  const innerWidth = width - left - right, innerHeight = height - top - bottom;
  const duration = Math.max(1, state.run.duration_ms);
  const maxDistance = state.run.config.max_distance_m;
  const x = (time) => left + time / duration * innerWidth;
  const y = (value) => top + (1 - Math.max(0, Math.min(maxDistance, value)) / maxDistance) * innerHeight;
  const ids = sensorIds();
  $('legend').innerHTML = ids.map((id, index) => `<span class="legend-item"><span class="legend-dot color-${index % colors.length}"></span>${escapeHtml(id)}</span>`).join('');
  let svg = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Sensor distance versus session time"><title>Recorded distance samples by sensor</title><desc>Samples are shown up to the playback position. Green shading marks the monitoring zone. Lines break at invalid samples and long gaps.</desc>`;
  const zoneY = y(state.run.config.zone_m);
  svg += `<rect x="${left}" y="${zoneY}" width="${innerWidth}" height="${top + innerHeight - zoneY}" fill="#bce88b09"/>`;
  for (let index = 0; index <= 4; index++) {
    const value = maxDistance * index / 4;
    const ypos = y(value), xpos = left + innerWidth * index / 4;
    svg += `<line x1="${left}" x2="${width-right}" y1="${ypos}" y2="${ypos}" stroke="#29383f" stroke-dasharray="2 5"/><text x="${left-12}" y="${ypos+3}" fill="#8298a3" font-size="9" font-family="monospace" text-anchor="end">${maxDistance >= 1000 ? (value/1000).toFixed(1)+'k' : value.toFixed(1)}</text><line x1="${xpos}" x2="${xpos}" y1="${top}" y2="${top+innerHeight}" stroke="#233138"/><text x="${xpos}" y="${height-8}" fill="#8298a3" font-size="9" font-family="monospace" text-anchor="middle">${(duration*index/4000).toFixed(2)}s</text>`;
  }
  svg += `<line x1="${left}" x2="${width-right}" y1="${zoneY}" y2="${zoneY}" stroke="#bce88b65" stroke-dasharray="5 5"/><text x="${width-right-5}" y="${zoneY-7}" fill="#a6ca86" font-size="8" font-family="monospace" text-anchor="end">ZONE ${escapeHtml(distance(state.run.config.zone_m))}</text><text x="${left}" y="10" fill="#8298a3" font-size="8" font-family="monospace">DISTANCE / m</text>`;
  ids.forEach((id, index) => {
    const color = colors[index % colors.length];
    let previous = null;
    for (const event of state.run.events) {
      if (event.sensor_id !== id || event.timestamp_ms > state.cursor || ['INPUT_REJECTED','SENSOR_RECOVERED'].includes(event.event)) continue;
      if (event.validity !== 'VALID' || event.distance_m == null) { previous = null; continue; }
      const xpos = x(event.timestamp_ms), ypos = y(event.distance_m);
      if (previous && event.timestamp_ms - previous.timestamp_ms <= state.run.config.max_sample_gap_ms) {
        svg += `<line x1="${x(previous.timestamp_ms)}" y1="${y(previous.distance_m)}" x2="${xpos}" y2="${ypos}" stroke="${color}" stroke-width="1.7"/>`;
      }
      svg += `<circle cx="${xpos}" cy="${ypos}" r="3.4" fill="#152126" stroke="${color}" stroke-width="1.7"><title>${escapeHtml(id)} · ${seconds(event.timestamp_ms)} · ${distance(event.distance_m)}</title></circle>`;
      previous = event;
    }
  });
  const cursorX = x(state.cursor);
  svg += `<line x1="${cursorX}" x2="${cursorX}" y1="${top}" y2="${top+innerHeight}" stroke="#e5eef1" opacity=".35"/><path d="M ${cursorX-3} ${top-5} L ${cursorX+3} ${top-5} L ${cursorX} ${top}" fill="#e5eef1"/></svg>`;
  $('chart').innerHTML = svg;
}
function renderEvents() {
  if (!state.run) return;
  const events = state.run.events.filter((event) => event.timestamp_ms <= state.cursor &&
    (state.sensorFilter === 'all' || event.sensor_id === state.sensorFilter) &&
    (state.eventFilter === 'all' || (state.eventFilter === 'alerts' ? ['ALERT_STARTED','ALERT_CLEARED'].includes(event.event) : ['SENSOR_ERROR','SENSOR_MISSING','SENSOR_RECOVERED'].includes(event.event))));
  $('event-count').textContent = events.length;
  $('events').innerHTML = events.length ? [...events].reverse().map((event) => `<tr><td>${seconds(event.timestamp_ms)}</td><td>${escapeHtml(event.sensor_id)}</td><td><span class="event-tag ${eventClass(event.event)}">${eventLabel(event.event)}</span></td><td>${distance(event.distance_m)}</td><td class="${event.alert_active ? 'alert-on' : 'alert-off'}">${event.alert_active ? 'ACTIVE' : 'CLEAR'}</td><td>${escapeHtml(event.message)}</td></tr>`).join('') : '<tr><td colspan="6" class="empty-table">No matching events at this playback position.</td></tr>';
}
function render() {
  if (!state.run) return;
  const snapshot = getSnapshot();
  $('metric-sensors').textContent = snapshot.size;
  const alerts = [...snapshot.values()].filter((event) => event.alert_active).length;
  const issues = [...snapshot.values()].filter((event) => event.stale || ['INVALID','MISSING'].includes(event.health)).length;
  $('metric-alerts').textContent = alerts;
  $('metric-issues').textContent = issues;
  $('metric-events').textContent = state.run.event_count;
  $('metric-alerts').closest('.metric').classList.toggle('alerted', alerts > 0);
  $('metric-issues').closest('.metric').classList.toggle('alerted', issues > 0);
  $('clock').textContent = seconds(state.cursor);
  $('duration').textContent = ' / ' + seconds(state.run.duration_ms);
  $('playback-state').textContent = state.playing ? 'PLAYING RECORDED SESSION' : state.cursor >= state.run.duration_ms ? 'SESSION COMPLETE' : 'PAUSED · RECORDED STATE';
  $('timeline').value = state.cursor;
  $('play').textContent = state.playing ? 'Ⅱ' : '▶';
  $('play').setAttribute('aria-label', state.playing ? 'Pause replay' : 'Play replay');
  renderSensors(snapshot);
  renderChart();
  renderEvents();
}
function selectRun(run, autoplay = false) {
  state.run = run;
  state.cursor = autoplay ? 0 : run.duration_ms;
  state.playing = autoplay;
  state.lastFrame = 0;
  state.sensorFilter = 'all';
  state.eventFilter = 'all';
  $('event-filter').value = 'all';
  $('sensor-filter').innerHTML = '<option value="all">All sensors</option>' + sensorIds().map((id) => `<option value="${escapeHtml(id)}">${escapeHtml(id)}</option>`).join('');
  $('timeline').disabled = false;
  $('timeline').max = run.duration_ms || 1;
  $('play').disabled = run.duration_ms === 0;
  $('export').href = `/api/runs/${run.id}/events.csv`;
  $('export').classList.remove('disabled');
  $('export').setAttribute('aria-disabled', 'false');
  $('session-label').textContent = run.title + ' · ' + run.id.slice(0,6);
  history.replaceState(null, '', '?run=' + run.id + location.hash);
  renderSessions();
  render();
}
async function loadRun(id) {
  const version = ++state.loadVersion;
  state.playing = false;
  error();
  try {
    const run = await api('/api/runs/' + id);
    if (version === state.loadVersion) selectRun(run);
  } catch (reason) { if (version === state.loadVersion) error(reason.message); }
}
async function refresh() {
  $('refresh').disabled = true;
  error();
  try {
    const [scenarios, runs, health] = await Promise.all([api('/api/scenarios'), api('/api/runs'), api('/api/health')]);
    state.scenarios = scenarios.scenarios;
    state.runs = runs.runs;
    $('connection').textContent = health.status === 'ready' ? '● Engine connected' : 'Engine missing';
    $('connection').className = 'connection ' + (health.status === 'ready' ? 'ready' : 'offline');
    renderScenarios(); renderSessions();
    if (health.status !== 'ready') { $('run').disabled = true; error('Build the C++ engine with make, then refresh.'); }
    if (!state.run) {
      const requested = new URLSearchParams(location.search).get('run');
      if (requested && !/^[0-9a-f]{32}$/.test(requested)) error('The session link is invalid. Select a saved session or run a new scenario.');
      else if (requested || state.runs.length) await loadRun(requested || state.runs[0].id);
    }
  } catch (reason) {
    $('connection').textContent = '● Service unavailable';
    $('connection').className = 'connection offline';
    $('run').disabled = true;
    error('Could not connect to the local service. Start make dashboard and refresh. ' + reason.message);
  } finally { $('refresh').disabled = false; }
}
$('run').addEventListener('click', async () => {
  if (state.busy) return;
  state.busy = true;
  state.playing = false;
  const version = ++state.loadVersion;
  $('run').disabled = true;
  $('run').textContent = 'Running scenario…';
  error();
  try {
    const run = await api('/api/runs', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({scenario_id:state.selectedScenario})});
    state.runs = (await api('/api/runs')).runs;
    if (version === state.loadVersion) selectRun(run, true);
    else renderSessions();
  } catch (reason) { error(reason.message); }
  finally { state.busy = false; $('run').innerHTML = 'Run scenario <span>↗</span>'; $('run').disabled = false; }
});
$('play').addEventListener('click', () => {
  if (!state.run) return;
  if (state.cursor >= state.run.duration_ms) state.cursor = 0;
  state.playing = !state.playing; state.lastFrame = 0; render();
});
$('timeline').addEventListener('input', () => { state.playing = false; state.cursor = Number($('timeline').value); render(); });
$('sensor-filter').addEventListener('change', () => { state.sensorFilter = $('sensor-filter').value; render(); });
$('event-filter').addEventListener('change', () => { state.eventFilter = $('event-filter').value; renderEvents(); });
$('refresh').addEventListener('click', refresh);
$('export').addEventListener('click', (event) => { if (!state.run) event.preventDefault(); });
function frame(now) {
  if (state.playing && state.run) {
    if (state.lastFrame) {
      state.cursor = Math.min(state.run.duration_ms, state.cursor + Math.min(now-state.lastFrame,250) * Number($('speed').value));
      if (state.cursor >= state.run.duration_ms) state.playing = false;
      render();
    }
    state.lastFrame = now;
  } else state.lastFrame = 0;
  requestAnimationFrame(frame);
}
refresh(); requestAnimationFrame(frame);
window.addEventListener('resize', renderChart);
