'use strict';
const $ = (id) => document.getElementById(id);
const state = {scenarios: [], streamProfiles: [], selectedProfile: 'two-sensor', runs: [], run: null, cursor: 0, playing: false, busy: false,
  selectedScenario: 'long-range', sensorFilter: 'all', eventFilter: 'all', lastFrame: 0, loadVersion: 0,
  connected: false, engineReady: false, streamReady: false, refreshing: false, stopping: false, stopRequestedId: null,
  activeStream: null, lastStream: null, liveVersion: 0, pollTimer: null, pollInFlight: false,
  streamActionError: '', streamPollError: '', importing: false, lastRender: 0, loadingRun: false,
  trialReports: [], reportRunId: null, selectedReportId: null, reportLoadVersion: 0,
  reportsLoading: false, reportsLoaded: false, evaluating: false};
const colors = ['#ff6b12', '#356fe6', '#9c58d2', '#c87806'];
const escapeHtml = (value) => String(value).replace(/[&<>"']/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const seconds = (ms) => (ms / 1000).toFixed(2) + ' s';
const distance = (value) => value == null ? '—' : value >= 1000 ? (value / 1000).toFixed(2) + ' km' : value.toFixed(2) + ' m';
const eventLabel = (value) => value.replaceAll('_', ' ');
const eventClass = (type) => type === 'ALERT_STARTED' ? 'alert' : ['ALERT_CLEARED','SENSOR_RECOVERED'].includes(type) ? 'clear' : ['SENSOR_ERROR','SENSOR_MISSING','INPUT_REJECTED'].includes(type) ? 'issue' : '';
function error(message = '') { $('error').textContent = message; $('error').hidden = !message; }
function streamError(message = '', source = 'action') {
  state[source === 'poll' ? 'streamPollError' : 'streamActionError'] = message;
  const combined = [state.streamActionError, state.streamPollError].filter(Boolean).join(' ');
  $('stream-error').textContent = combined;
  $('stream-error').hidden = !combined;
}
const isRunning = (run) => run?.kind === 'stream' && run.status === 'running';
const runStatus = (run) => run.status || 'completed';
const isTrial = (run) => run?.kind === 'trial_import';
const trialSource = (run) => run.trial?.source_type === 'physical_trial' ? 'Physical trial · user declared' : 'Imported simulation';
const latestEventTime = (run) => run.events.reduce((time, event) => Math.max(time, event.timestamp_ms), 0);
function renderControls() {
  const active = isRunning(state.activeStream);
  const stopping = state.stopping || (active && state.stopRequestedId === state.activeStream.id);
  const unavailable = state.busy || state.refreshing || state.loadingRun || !state.connected;
  $('refresh').disabled = state.busy || state.refreshing || state.stopping;
  $('run').disabled = unavailable || active || !state.engineReady;
  $('start-stream').disabled = unavailable || active || !state.streamReady;
  $('stream-profile').disabled = unavailable || active || !state.streamReady;
  $('trial-fields').disabled = unavailable || active || state.stopping;
  $('import-trial').textContent = state.importing ? 'Importing…' : 'Import recording';
  $('import-availability').textContent = active ? 'Import becomes available when the active simulation ends.' : !state.connected ? 'Waiting for the local service…' : 'The complete recording is checked before it is saved.';
  const evaluable = isTrial(state.run) && state.run.events.length > 0;
  const reportsReady = state.reportRunId === state.run?.id && state.reportsLoaded && !state.reportsLoading;
  const reportLimit = state.trialReports.length >= 20;
  $('evaluation-fields').disabled = unavailable || active || state.stopping || !evaluable || !reportsReady || reportLimit;
  $('evaluate-trial').textContent = state.evaluating ? 'Comparing…' : 'Compare and save report';
  $('evaluation-report').disabled = unavailable || state.stopping || !reportsReady || !state.trialReports.length;
  $('evaluation-reload').disabled = unavailable || state.stopping || !isTrial(state.run) || state.reportsLoading;
  $('evaluation-download').disabled = unavailable || state.stopping || !reportsReady || !state.selectedReportId;
  $('evaluation-availability').textContent = !evaluable ? 'A recording must contain events before it can be evaluated.'
    : state.evaluating ? 'Comparing the complete saved recording and saving the report…'
    : state.reportsLoading ? 'Loading saved comparisons…'
    : !state.reportsLoaded ? 'Use Reload reports to load saved comparisons before creating another report.'
    : active ? 'Comparison becomes available when the active simulation ends.'
    : !state.connected ? 'Waiting for the local service…'
    : unavailable || state.stopping ? 'Wait for the current operation to finish.'
    : reportLimit ? 'This recording has reached its limit of 20 immutable reports.'
    : `Reference times use the recording's session clock and may extend past its last event at ${state.run.duration_ms.toLocaleString()} ms. Comparison uses the complete recording, regardless of playback position.`;
  $('stop-stream').disabled = !active || stopping || !state.connected;
  $('stop-stream').textContent = stopping ? 'Stopping…' : 'Stop simulation';
  $('open-stream').hidden = !active || state.activeStream.id === state.run?.id;
  if (active) {
    $('stream-status').textContent = `${stopping ? 'Stop requested' : 'Simulation running'} · ${state.activeStream.id.slice(0,6)}. Replay and new simulation starts are paused until it ends.`;
  } else if (state.lastStream) {
    const run = state.lastStream;
    $('stream-status').textContent = `Simulation ${runStatus(run)} · ${run.id.slice(0,6)}. ${run.error || 'Saved events remain available in session history.'}`;
  } else {
    $('stream-status').textContent = !state.connected ? 'Waiting for the local service…' : !state.streamReady ? 'Streaming engine unavailable. Build with make dashboard, then refresh.' : 'Ready to stream. Inputs are simulated; no physical sensors are connected.';
  }
}
function rememberRun(run) {
  const previous = state.runs.find((item) => item.id === run.id);
  const previousStatus = previous && runStatus(previous);
  if (previous) state.runs = state.runs.map((item) => item.id === run.id ? {...item, ...run} : item);
  else state.runs.unshift({...run});
  if (!previous || previousStatus !== runStatus(run)) renderSessions();
}
async function api(path, options = {}) {
  const response = await fetch(path, {...options, signal: AbortSignal.timeout(15000)});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'Request failed');
  return result;
}
function scenario() { return state.scenarios.find((item) => item.id === state.selectedScenario); }
function sensorConfig(id) {
  return state.run.sensors?.find((sensor) => sensor.sensor_id === id)?.config ?? state.run.config;
}
function renderScenarioConfig() {
  const selected = scenario();
  if (!selected) return;
  const config = selected.config;
  const definitions = selected.sensors ?? [];
  $('scenario-config').innerHTML = definitions.length
    ? definitions.map((sensor) => `<dt>${escapeHtml(sensor.sensor_id)} boundary</dt><dd>&lt; ${distance(sensor.config.zone_m)}</dd><dt>${escapeHtml(sensor.sensor_id)} missing after</dt><dd>${seconds(sensor.config.missing_after_ms)}</dd>`).join('')
    : `<dt>Monitoring zone</dt><dd>&lt; ${distance(config.zone_m)}</dd><dt>Alert duration</dt><dd>${seconds(config.required_duration_ms)}</dd><dt>Missing after</dt><dd>${seconds(config.missing_after_ms)}</dd>`;
  renderControls();
}
function renderScenarios() {
  $('scenarios').innerHTML = state.scenarios.map((item) => `<label class="scenario-option"><input type="radio" name="scenario" value="${escapeHtml(item.id)}" ${item.id === state.selectedScenario ? 'checked' : ''}><span>${escapeHtml(item.title)}<small>${escapeHtml(item.description)}</small></span></label>`).join('');
  $('scenarios').querySelectorAll('input').forEach((input) => input.addEventListener('change', () => {
    state.selectedScenario = input.value;
    renderScenarioConfig();
  }));
  renderScenarioConfig();
}
function renderStreamProfiles() {
  if (!state.streamProfiles.some((item) => item.id === state.selectedProfile)) state.selectedProfile = state.streamProfiles[0]?.id || 'two-sensor';
  $('stream-profile').innerHTML = state.streamProfiles.map((item) =>
    `<option value="${escapeHtml(item.id)}">${escapeHtml(item.title)}</option>`).join('');
  $('stream-profile').value = state.selectedProfile;
  $('stream-profile-description').textContent = state.streamProfiles.find((item) => item.id === state.selectedProfile)?.description || '';
  renderControls();
}
function renderSessions() {
  $('session-count').textContent = state.runs.length;
  $('sessions').innerHTML = state.runs.length ? state.runs.map((run) => {
    const when = new Date(run.created_at).toLocaleString([], {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'});
    const status = run.kind === 'stream' ? ` · ${runStatus(run).toUpperCase()}` : '';
    const source = isTrial(run) ? `<small class="session-source">${trialSource(run)}</small>` : '';
    return `<button class="session-button ${run.id === state.run?.id ? 'selected' : ''}" data-run="${run.id}" aria-label="Open ${escapeHtml(run.title)} session ${run.id.slice(0,6)}${escapeHtml(status)}"><span class="session-marker">${isRunning(run) ? '●' : '◷'}</span><span>${escapeHtml(run.title)}${source}<small>${escapeHtml(when)} · ${run.id.slice(0,6)}${escapeHtml(status)}</small></span></button>`;
  }).join('') : '<p class="muted">No sessions yet. Run a scenario to save your first one.</p>';
  $('sessions').querySelectorAll('button').forEach((button) => button.addEventListener('click', () => loadRun(button.dataset.run)));
}
function getSnapshot() {
  const sensors = new Map();
  if (!state.run) return sensors;
  // Definitions establish expectations, not observations or generated events.
  for (const definition of state.run.sensors ?? []) {
    if (definition.registered_at_ms > state.cursor) continue;
    sensors.set(definition.sensor_id, {sensor_id: definition.sensor_id, health: 'UNKNOWN', zone: 'UNKNOWN',
      validity: 'UNKNOWN', alert_active: false, lastDistance: null, lastReadingMs: null});
  }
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
      state.cursor - sensor.lastReadingMs > sensorConfig(sensor.sensor_id).max_sample_gap_ms;
    if (sensor.stale) sensor.zone = 'UNKNOWN';
  }
  return sensors;
}
function sensorIds() {
  return state.run ? [...new Set([
    ...(state.run.sensors ?? []).map((sensor) => sensor.sensor_id),
    ...state.run.events.filter((event) => event.event !== 'INPUT_REJECTED').map((event) => event.sensor_id),
  ])] : [];
}
function renderSensors(snapshot) {
  $('sensor-total').textContent = snapshot.size;
  const allIds = sensorIds();
  $('sensors').innerHTML = snapshot.size ? [...snapshot].map(([id, event]) => {
    const colorClass = "color-" + (allIds.indexOf(id) % colors.length);
    const fresh = event.health === 'HEALTHY' && event.validity === 'VALID' && !event.stale;
    const label = event.health === 'HEALTHY' && event.stale ? 'STALE' : event.health;
    const readingLabel = event.lastReadingMs == null
      ? (event.health === 'UNKNOWN' ? 'AWAITING FIRST READING' : 'NO READINGS RECEIVED')
      : fresh ? 'LATEST MEASUREMENT' : 'LAST READING · NOT CURRENT';
    const config = sensorConfig(id);
    return `<button class="sensor-card ${state.sensorFilter === id ? 'selected' : ''}" data-sensor="${escapeHtml(id)}" aria-label="Inspect sensor ${escapeHtml(id)}"><span class="sensor-name"><span class="sensor-icon ${colorClass}">◈</span>${escapeHtml(id)}<span class="health-label health-${label.toLowerCase()}">${escapeHtml(label)}</span></span><span class="sensor-meta"><span>ZONE ${escapeHtml(event.zone)}</span><span class="${event.alert_active ? 'alert-on' : ''}">ALERT ${event.alert_active ? 'ACTIVE' : 'CLEAR'}</span></span><span class="sensor-distance">${distance(event.lastDistance)}<small>${readingLabel}</small></span><span class="sensor-settings"><span>Boundary &lt; ${distance(config.zone_m)}</span><span>Missing after ${seconds(config.missing_after_ms)}</span><span>Alert after ${seconds(config.required_duration_ms)}</span><span>Sample gap ${seconds(config.max_sample_gap_ms)}</span></span></button>`;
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
  const allIds = sensorIds();
  const ids = state.sensorFilter === 'all' ? allIds : allIds.filter((id) => id === state.sensorFilter);
  const maxDistance = Math.max(...(ids.length ? ids.map((id) => sensorConfig(id).max_distance_m) : [state.run.config.max_distance_m]));
  const x = (time) => left + time / duration * innerWidth;
  const y = (value) => top + (1 - Math.max(0, Math.min(maxDistance, value)) / maxDistance) * innerHeight;
  $('legend').innerHTML = ids.map((id) => `<span class="legend-item"><span class="legend-dot color-${allIds.indexOf(id) % colors.length}"></span>${escapeHtml(id)} · &lt; ${distance(sensorConfig(id).zone_m)}</span>`).join('');
  const zones = new Map();
  for (const id of ids) {
    const zone = sensorConfig(id).zone_m;
    if (!zones.has(zone)) zones.set(zone, []);
    zones.get(zone).push(id);
  }
  if (!zones.size) zones.set(state.run.config.zone_m, []);
  const sharedZone = zones.size === 1;
  $('zone-note').textContent = sharedZone ? 'Shaded area is inside the monitoring zone' : 'Dashed lines mark sensor boundaries. Select a sensor to shade its zone.';
  $('zone-key').classList.toggle('multiple', !sharedZone);
  let svg = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Sensor distance versus session time"><title>Recorded distance samples by sensor</title><desc>Samples are shown up to the playback position. Dashed lines mark configured boundaries. Lines break at invalid samples and each sensor's maximum sample gap.</desc>`;
  if (sharedZone) {
    const zoneY = y(zones.keys().next().value);
    svg += `<rect x="${left}" y="${zoneY}" width="${innerWidth}" height="${top + innerHeight - zoneY}" fill="#ff6b120b"/>`;
  }
  for (let index = 0; index <= 4; index++) {
    const value = maxDistance * (index / 4);
    const ypos = y(value), xpos = left + innerWidth * index / 4;
    svg += `<line x1="${left}" x2="${width-right}" y1="${ypos}" y2="${ypos}" stroke="#e7e5df" stroke-dasharray="2 5"/><text x="${left-12}" y="${ypos+3}" fill="#8e8d86" font-size="9" font-family="monospace" text-anchor="end">${maxDistance >= 1000 ? (value/1000).toFixed(1)+'k' : value.toFixed(1)}</text><line x1="${xpos}" x2="${xpos}" y1="${top}" y2="${top+innerHeight}" stroke="#efeee9"/><text x="${xpos}" y="${height-8}" fill="#8e8d86" font-size="9" font-family="monospace" text-anchor="middle">${(duration*index/4000).toFixed(2)}s</text>`;
  }
  for (const [zone, zoneIds] of zones) {
    const zoneY = y(zone);
    const color = sharedZone ? colors[0] : colors[allIds.indexOf(zoneIds[0]) % colors.length];
    svg += `<line class="zone-boundary" x1="${left}" x2="${width-right}" y1="${zoneY}" y2="${zoneY}" stroke="${color}" opacity=".5" stroke-dasharray="5 5"><title>${escapeHtml(zoneIds.join(', '))} boundary: ${distance(zone)}</title></line><text x="${width-right-5}" y="${zoneY-7}" fill="${color}" font-size="8" font-family="monospace" text-anchor="end">ZONE ${distance(zone)}</text>`;
  }
  svg += `<text x="${left}" y="10" fill="#8e8d86" font-size="8" font-family="monospace">DISTANCE / m</text>`;
  const chartEvents = state.run.events.filter((event) => event.timestamp_ms <= state.cursor && ids.includes(event.sensor_id) && !['INPUT_REJECTED','SENSOR_RECOVERED'].includes(event.event));
  const visibleChartEvents = chartEvents.slice(-1000);
  $('chart-window').hidden = chartEvents.length <= 1000;
  $('chart-window').textContent = `Chart shows the latest 1,000 of ${chartEvents.length.toLocaleString()} matching events at this position. Earlier events remain available in playback and CSV export.`;
  let sampleCount = 0;
  ids.forEach((id) => {
    const color = colors[allIds.indexOf(id) % colors.length];
    let previous = null;
    for (const event of visibleChartEvents) {
      if (event.sensor_id !== id) continue;
      if (event.validity !== 'VALID' || event.distance_m == null) { previous = null; continue; }
      const xpos = x(event.timestamp_ms), ypos = y(event.distance_m);
      if (previous && event.timestamp_ms - previous.timestamp_ms <= sensorConfig(id).max_sample_gap_ms) {
        svg += `<line x1="${x(previous.timestamp_ms)}" y1="${y(previous.distance_m)}" x2="${xpos}" y2="${ypos}" stroke="${color}" stroke-width="1.7"/>`;
      }
      svg += `<circle cx="${xpos}" cy="${ypos}" r="3.4" fill="#ffffff" stroke="${color}" stroke-width="1.7"><title>${escapeHtml(id)} · ${seconds(event.timestamp_ms)} · ${distance(event.distance_m)}</title></circle>`;
      sampleCount++;
      previous = event;
    }
  });
  if (!sampleCount) svg += `<text x="${left + innerWidth / 2}" y="${top + innerHeight / 3}" fill="#8e8d86" font-size="11" text-anchor="middle">No distance readings at this time</text>`;
  const cursorX = x(state.cursor);
  svg += `<line x1="${cursorX}" x2="${cursorX}" y1="${top}" y2="${top+innerHeight}" stroke="#353531" opacity=".28"/><path d="M ${cursorX-3} ${top-5} L ${cursorX+3} ${top-5} L ${cursorX} ${top}" fill="#353531" opacity=".55"/></svg>`;
  $('chart').innerHTML = svg;
}
function renderEvents() {
  if (!state.run) return;
  const events = state.run.events.filter((event) => event.timestamp_ms <= state.cursor &&
    (state.sensorFilter === 'all' || event.sensor_id === state.sensorFilter) &&
    (state.eventFilter === 'all' || (state.eventFilter === 'alerts' ? ['ALERT_STARTED','ALERT_CLEARED'].includes(event.event) : ['SENSOR_ERROR','SENSOR_MISSING','SENSOR_RECOVERED'].includes(event.event))));
  $('event-count').textContent = events.length;
  $('event-window').hidden = events.length <= 500;
  $('event-window').textContent = `Showing the latest 500 of ${events.length.toLocaleString()} matching events at this position. CSV export includes the complete session.`;
  $('events').innerHTML = events.length ? events.slice(-500).reverse().map((event) => `<tr><td>${seconds(event.timestamp_ms)}</td><td>${escapeHtml(event.sensor_id)}</td><td><span class="event-tag ${eventClass(event.event)}">${eventLabel(event.event)}</span></td><td>${distance(event.distance_m)}</td><td class="${event.alert_active ? 'alert-on' : 'alert-off'}">${event.alert_active ? 'ACTIVE' : 'CLEAR'}</td><td>${escapeHtml(event.message)}</td></tr>`).join('') : '<tr><td colspan="6" class="empty-table">No matching events at this playback position.</td></tr>';
}
function render() {
  if (!state.run) return;
  const live = isRunning(state.run);
  const status = runStatus(state.run);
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
  $('playback-state').textContent = live ? 'LIVE SIMULATION · SAVED EVENTS' : state.playing ? 'PLAYING RECORDED SESSION' : state.cursor >= state.run.duration_ms ? 'END OF SAVED EVENTS' : 'PAUSED · RECORDED STATE';
  $('simulation-label').textContent = isTrial(state.run) ? trialSource(state.run).toUpperCase() : live ? 'LIVE SIMULATION' : 'SIMULATION';
  $('sensor-caption').textContent = live ? 'State at latest saved event' : 'Recorded state at playback position';
  $('session-status').hidden = state.run.kind !== 'stream' && !isTrial(state.run);
  $('session-status').classList.toggle('failed', status === 'failed');
  $('session-status').textContent = isTrial(state.run) ? `${trialSource(state.run)}. Reviewing uploaded events with the supplied monitor settings.` : live ? 'Live simulation is running. Following saved sensor events; playback becomes available when the session ends.' : `Simulation ${status}. ${state.run.error || 'Saved events are available for playback and CSV export.'}`;
  $('timeline').disabled = live || state.run.duration_ms === 0;
  $('timeline').max = state.run.duration_ms || 1;
  $('play').disabled = live || state.run.duration_ms === 0;
  $('speed').disabled = live;
  $('export').classList.toggle('disabled', live);
  $('export').setAttribute('aria-disabled', String(live));
  $('timeline').value = state.cursor;
  $('play').textContent = state.playing ? 'Ⅱ' : '▶';
  $('play').setAttribute('aria-label', state.playing ? 'Pause replay' : 'Play replay');
  renderSensors(snapshot);
  renderChart();
  renderEvents();
}
function evaluationError(message = '') {
  $('evaluation-error').textContent = message;
  $('evaluation-error').hidden = !message;
}
function selectedReport() {
  return state.reportRunId === state.run?.id
    ? state.trialReports.find((report) => report.id === state.selectedReportId) : null;
}
function renderEvaluationReport() {
  const report = selectedReport();
  $('evaluation-result').hidden = !report;
  if (!report) return;
  const result = report.result;
  $('evaluation-report-info').textContent = `Saved ${new Date(report.created_at).toLocaleString()} · Sensor ${report.sensor_id} · ${result.truth_intervals.toLocaleString()} reference intervals`;
  const metrics = [
    ['Intervals with an alert start', result.detected_intervals], ['Missed intervals', result.missed_intervals],
    ['Unmatched alert starts', result.unmatched_alert_starts], ['Sensor missing events', result.sensor_missing_events],
    ['Sensor error events', result.sensor_error_events], ['Sensor recovered events', result.sensor_recovered_events],
  ];
  $('evaluation-metrics').innerHTML = metrics.map(([label, value]) => `<div><dt>${escapeHtml(label)}</dt><dd>${escapeHtml(value.toLocaleString())}</dd></div>`).join('');
  const delays = result.first_alert_delay_ms;
  $('evaluation-delays').textContent = delays.length
    ? delays.slice(0, 100).map((value) => `${value.toLocaleString()} ms`).join(' · ') + (delays.length > 100 ? ` · Showing the first 100 of ${delays.length.toLocaleString()} delays. Download the report JSON for all values.` : '')
    : 'No matched intervals; no first alert delays.';
  const csvLines = report.truth_csv.split(/\r\n|\n|\r/);
  $('evaluation-labels').textContent = csvLines.slice(0, 101).join('\n');
  $('evaluation-label-window').textContent = report.intervals.length > 100
    ? `Showing the header and first 100 of ${report.intervals.length.toLocaleString()} reference intervals. Download the report JSON for the complete original CSV and all results.`
    : 'Labels supplied for this comparison. The report JSON retains the exact original CSV text.';
  $('evaluation-hash').textContent = report.truth_hash;
  $('evaluation-algorithm').textContent = report.algorithm;
  $('evaluation-id').textContent = report.id;
}
function renderTrialReports() {
  if (!state.trialReports.some((report) => report.id === state.selectedReportId)) state.selectedReportId = state.trialReports[0]?.id || null;
  $('evaluation-report-count').textContent = `(${state.trialReports.length}/20)`;
  $('evaluation-report').innerHTML = state.trialReports.length
    ? state.trialReports.map((report, index) => `<option value="${escapeHtml(report.id)}">${index === 0 ? 'Latest · ' : ''}${escapeHtml(new Date(report.created_at).toLocaleString())} · ${escapeHtml(report.id.slice(0, 6))}</option>`).join('')
    : '<option value="">No saved comparisons</option>';
  $('evaluation-report').value = state.selectedReportId || '';
  renderEvaluationReport();
  renderControls();
}
async function loadTrialReports(runId, selection = state.loadVersion) {
  const version = ++state.reportLoadVersion;
  state.reportsLoading = true;
  state.reportsLoaded = false;
  renderControls();
  try {
    const {reports} = await api(`/api/trials/${runId}/reports`);
    if (version !== state.reportLoadVersion || selection !== state.loadVersion || runId !== state.run?.id) return;
    state.trialReports = reports;
    state.reportsLoaded = true;
    renderTrialReports();
  } catch (reason) {
    if (version === state.reportLoadVersion && selection === state.loadVersion && runId === state.run?.id) evaluationError('Could not load saved comparisons. Use Reload reports to retry. ' + reason.message);
  } finally {
    if (version === state.reportLoadVersion) { state.reportsLoading = false; renderControls(); }
  }
}
function selectRun(run, autoplay = false) {
  state.run = run;
  if (state.reportRunId !== run.id) {
    ++state.reportLoadVersion;
    state.reportRunId = run.id;
    state.trialReports = [];
    state.selectedReportId = null;
    state.reportsLoading = false;
    state.reportsLoaded = false;
    $('evaluation-form').reset();
    $('evaluation-status').hidden = true;
    evaluationError();
    renderTrialReports();
  }
  $('trial-details').hidden = !isTrial(run);
  if (isTrial(run)) {
    $('trial-title').textContent = run.title;
    $('trial-source').textContent = trialSource(run) + (run.trial?.source_type === 'physical_trial' ? '. The uploader declared physical input; this import does not verify the device or field performance.' : '. This recording contains simulated input.');
    $('trial-notes').textContent = run.trial?.notes || 'No trial notes supplied.';
    $('trial-config').textContent = run.trial?.config_text || '';
    $('trial-csv-hash').textContent = run.source_hash || 'Unavailable';
    $('trial-config-hash').textContent = run.trial?.config_hash || 'Unavailable';
    loadTrialReports(run.id);
  }
  if (run.kind === 'stream' && state.streamProfiles.some((item) => item.id === run.profile)) {
    state.selectedProfile = run.profile;
    renderStreamProfiles();
  }
  state.cursor = isRunning(run) ? latestEventTime(run) : autoplay ? 0 : run.duration_ms;
  state.playing = !isRunning(run) && autoplay && run.duration_ms > 0;
  state.lastFrame = 0;
  state.sensorFilter = 'all';
  state.eventFilter = 'all';
  $('event-filter').value = 'all';
  $('sensor-filter').innerHTML = '<option value="all">All sensors</option>' + sensorIds().map((id) => `<option value="${escapeHtml(id)}">${escapeHtml(id)}</option>`).join('');
  $('export').href = `/api/runs/${run.id}/events.csv`;
  $('export').classList.remove('disabled');
  $('export').setAttribute('aria-disabled', 'false');
  $('session-label').textContent = run.title + ' · ' + run.id.slice(0,6);
  history.replaceState(null, '', '?run=' + run.id + location.hash);
  renderSessions();
  renderControls();
  render();
  schedulePoll(0);
}
function updateSelectedRun(run) {
  state.run = run;
  state.cursor = isRunning(run) ? latestEventTime(run) : run.duration_ms;
  state.playing = false;
  const ids = sensorIds();
  const options = [...$('sensor-filter').options].slice(1).map((option) => option.value);
  if (ids.join('\n') !== options.join('\n')) {
    $('sensor-filter').innerHTML = '<option value="all">All sensors</option>' + ids.map((id) => `<option value="${escapeHtml(id)}">${escapeHtml(id)}</option>`).join('');
    if (!ids.includes(state.sensorFilter)) state.sensorFilter = 'all';
    $('sensor-filter').value = state.sensorFilter;
  }
  render();
}
async function loadRun(id) {
  const version = ++state.loadVersion;
  state.loadingRun = true;
  state.playing = false;
  renderControls();
  error();
  try {
    const run = await api('/api/runs/' + id);
    if (version === state.loadVersion) { rememberRun(run); selectRun(run); }
  } catch (reason) { if (version === state.loadVersion) error(reason.message); }
  finally { if (version === state.loadVersion) { state.loadingRun = false; renderControls(); } }
}
function schedulePoll(delay = isRunning(state.activeStream) || isRunning(state.run) ? 200 : 1500) {
  clearTimeout(state.pollTimer);
  state.pollTimer = setTimeout(pollStreams, delay);
}
async function pollStreams() {
  if (state.pollInFlight || state.busy || state.refreshing || state.stopping) { schedulePoll(); return; }
  state.pollInFlight = true;
  const version = state.liveVersion;
  const selection = state.loadVersion;
  const selectedId = isRunning(state.run) ? state.run.id : null;
  const previousActive = state.activeStream;
  try {
    // One poll cycle at a time. Selection and lifecycle versions reject stale responses.
    const [active, selected] = await Promise.all([
      api('/api/streams/active'), selectedId ? api('/api/runs/' + selectedId) : Promise.resolve(null),
    ]);
    // Fetch terminal history before replacing active state so a failed read is retried.
    let finished = null;
    if (previousActive && previousActive.id !== active.run?.id) {
      finished = selected?.id === previousActive.id && !isRunning(selected)
        ? selected : await api('/api/runs/' + previousActive.id);
    }
    if (version !== state.liveVersion) return;
    state.connected = true;
    $('connection').textContent = state.engineReady ? '● Engine connected' : 'Engine missing';
    $('connection').className = 'connection ' + (state.engineReady ? 'ready' : 'offline');
    state.activeStream = active.run;
    if (active.run) rememberRun(active.run);
    if (selected) {
      rememberRun(selected);
      if (selection === state.loadVersion && selectedId === state.run?.id) updateSelectedRun(selected);
      if (!isRunning(selected)) state.lastStream = selected;
    }
    if (finished) {
      state.lastStream = finished;
      rememberRun(finished);
      if (selection === state.loadVersion && finished.id === state.run?.id && isRunning(state.run)) updateSelectedRun(finished);
    }
    streamError('', 'poll');
  } catch (reason) {
    if (version === state.liveVersion) {
      state.connected = false;
      $('connection').textContent = '● Service unavailable';
      $('connection').className = 'connection offline';
      streamError('Live updates are unavailable. Showing the last saved state; retrying automatically. You can also refresh. ' + reason.message, 'poll');
    }
  } finally {
    state.pollInFlight = false;
    renderControls();
    schedulePoll();
  }
}
async function refresh() {
  if (state.refreshing || state.busy || state.stopping) return;
  state.refreshing = true;
  ++state.liveVersion;
  const selection = state.loadVersion;
  $('refresh').disabled = true;
  renderControls();
  error();
  try {
    const [scenarios, profiles, runs, health, active] = await Promise.all([api('/api/scenarios'), api('/api/stream-profiles'), api('/api/runs'), api('/api/health'), api('/api/streams/active')]);
    state.scenarios = scenarios.scenarios;
    state.streamProfiles = profiles.profiles;
    state.runs = runs.runs;
    state.connected = true;
    state.engineReady = health.status === 'ready';
    state.streamReady = health.stream_engine_available === true;
    state.activeStream = active.run;
    if (active.run) rememberRun(active.run);
    streamError(); streamError('', 'poll');
    $('connection').textContent = health.status === 'ready' ? '● Engine connected' : 'Engine missing';
    $('connection').className = 'connection ' + (health.status === 'ready' ? 'ready' : 'offline');
    renderScenarios(); renderStreamProfiles(); renderSessions();
    if (health.status !== 'ready') error('Build the C++ engine with make, then refresh.');
    if (selection === state.loadVersion && !state.run) {
      const requested = new URLSearchParams(location.search).get('run');
      if (requested && !/^[0-9a-f]{32}$/.test(requested)) error('The session link is invalid. Select a saved session or run a new scenario.');
      else if (requested || active.run || state.runs.length) await loadRun(requested || active.run?.id || state.runs[0].id);
    } else if (selection === state.loadVersion) await loadRun(state.run.id);
  } catch (reason) {
    state.connected = false;
    $('connection').textContent = '● Service unavailable';
    $('connection').className = 'connection offline';
    $('run').disabled = true;
    error('Could not connect to the local service. Start make dashboard and refresh. ' + reason.message);
  } finally {
    state.refreshing = false;
    $('refresh').disabled = false;
    renderControls();
    schedulePoll();
  }
}
$('run').addEventListener('click', async () => {
  if (state.busy || state.refreshing || isRunning(state.activeStream) || !state.connected) return;
  state.busy = true;
  ++state.liveVersion;
  state.playing = false;
  const version = ++state.loadVersion;
  renderControls();
  $('run').textContent = 'Running scenario…';
  error();
  try {
    const run = await api('/api/runs', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({scenario_id:state.selectedScenario})});
    state.runs = (await api('/api/runs')).runs;
    if (version === state.loadVersion) selectRun(run, true);
    else renderSessions();
  } catch (reason) { error(reason.message); }
  finally { state.busy = false; $('run').innerHTML = 'Run scenario <span>↗</span>'; renderControls(); schedulePoll(0); }
});
$('trial-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (state.busy || state.refreshing || state.stopping || isRunning(state.activeStream) || !state.connected) return;
  if (!$('trial-form').reportValidity()) return;
  $('import-error').hidden = true;
  $('import-status').hidden = true;
  const eventsFile = $('import-events').files[0];
  const configFile = $('import-config').files[0];
  const title = $('import-name').value.trim();
  if (!title || !eventsFile || !configFile || eventsFile.size > 8 * 1024 * 1024 || configFile.size > 4096) {
    $('import-error').textContent = !title ? 'Enter a session title.' : !eventsFile || !configFile ? 'Choose both the event CSV and its configuration.' : eventsFile.size > 8 * 1024 * 1024 ? 'The event CSV must be at most 8 MiB.' : 'The configuration must be at most 4 KiB.';
    $('import-error').hidden = false;
    return;
  }
  const source_type = $('import-source').value;
  const notes = $('import-notes').value;
  state.busy = true;
  state.importing = true;
  ++state.liveVersion;
  const selection = ++state.loadVersion;
  state.playing = false;
  renderControls();
  try {
    const [eventsBytes, configBytes] = await Promise.all([eventsFile.arrayBuffer(), configFile.arrayBuffer()]);
    const decoder = new TextDecoder('utf-8', {fatal:true, ignoreBOM:true});
    const events_csv = decoder.decode(eventsBytes);
    const config_text = decoder.decode(configBytes);
    const run = await api('/api/trials', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({title,source_type,notes,config_text,events_csv})});
    rememberRun(run);
    if (selection === state.loadVersion) selectRun(run);
    $('trial-form').reset();
    $('import-status').textContent = `Saved “${run.title}” with ${run.event_count.toLocaleString()} events. Select it in session history to review it again.`;
    $('import-status').hidden = false;
  } catch (reason) {
    $('import-error').textContent = `Could not import the recording. ${reason.message}`;
    $('import-error').hidden = false;
  } finally {
    state.busy = false;
    state.importing = false;
    renderControls(); schedulePoll(0);
  }
});
$('evaluation-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if ($('evaluation-fields').disabled || !isTrial(state.run)) return;
  if (!$('evaluation-form').reportValidity()) return;
  evaluationError();
  $('evaluation-status').hidden = true;
  const truthFile = $('evaluation-truth').files[0];
  if (!truthFile || truthFile.size > 64 * 1024) {
    evaluationError(!truthFile ? 'Choose an independent reference interval CSV.' : 'The reference interval CSV must be at most 64 KiB.');
    return;
  }
  const runId = state.run.id;
  const selection = state.loadVersion;
  state.busy = true;
  state.evaluating = true;
  state.playing = false;
  ++state.liveVersion;
  renderControls();
  try {
    const truth_csv = new TextDecoder('utf-8', {fatal:true, ignoreBOM:true}).decode(await truthFile.arrayBuffer());
    if (selection !== state.loadVersion || runId !== state.run?.id) return;
    const report = await api(`/api/trials/${runId}/reports`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({truth_csv})});
    if (selection !== state.loadVersion || runId !== state.run?.id) return;
    state.trialReports = [report, ...state.trialReports.filter((item) => item.id !== report.id)];
    state.selectedReportId = report.id;
    $('evaluation-form').reset();
    $('evaluation-status').textContent = 'Comparison saved. The report preserves the supplied reference labels and complete results.';
    $('evaluation-status').hidden = false;
    renderTrialReports();
  } catch (reason) {
    if (selection === state.loadVersion && runId === state.run?.id) evaluationError('Could not save the comparison. ' + reason.message);
  } finally {
    state.busy = false;
    state.evaluating = false;
    renderControls(); schedulePoll(0);
  }
});
$('evaluation-report').addEventListener('change', () => {
  state.selectedReportId = $('evaluation-report').value;
  renderEvaluationReport(); renderControls();
});
$('evaluation-reload').addEventListener('click', () => {
  if ($('evaluation-reload').disabled || !isTrial(state.run)) return;
  evaluationError();
  loadTrialReports(state.run.id);
});
$('evaluation-download').addEventListener('click', () => {
  const report = selectedReport();
  if ($('evaluation-download').disabled || !report) return;
  const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2) + '\n'], {type:'application/json'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = `sentry-${report.run_id.slice(0, 8)}-report-${report.id.slice(0, 8)}.json`;
  document.body.append(link);
  link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
$('start-stream').addEventListener('click', async () => {
  if (state.busy || state.refreshing || isRunning(state.activeStream) || !state.connected) return;
  state.busy = true;
  ++state.liveVersion;
  const selection = ++state.loadVersion;
  state.playing = false;
  $('start-stream').textContent = 'Starting…';
  renderControls();
  error(); streamError();
  try {
    const run = await api('/api/streams', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({profile_id:state.selectedProfile})});
    state.activeStream = isRunning(run) ? run : null;
    state.lastStream = run;
    rememberRun(run);
    if (selection === state.loadVersion) selectRun(run);
  } catch (reason) { streamError('Could not start the simulation. ' + reason.message); }
  finally {
    state.busy = false;
    $('start-stream').textContent = 'Start live simulation';
    renderControls(); schedulePoll(0);
  }
});
$('stop-stream').addEventListener('click', async () => {
  if (!isRunning(state.activeStream) || state.stopping || state.stopRequestedId === state.activeStream.id) return;
  const id = state.activeStream.id;
  state.stopping = true;
  ++state.liveVersion;
  renderControls(); streamError();
  try {
    const run = await api('/api/streams/' + id + '/stop', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
    state.stopRequestedId = isRunning(run) ? id : null;
    state.activeStream = isRunning(run) ? run : null;
    state.lastStream = run;
    rememberRun(run);
    if (run.id === state.run?.id) updateSelectedRun(run);
  } catch (reason) { streamError('Could not stop the simulation. ' + reason.message); }
  finally { state.stopping = false; renderControls(); schedulePoll(0); }
});
$('open-stream').addEventListener('click', () => { if (state.activeStream) loadRun(state.activeStream.id); });
$('stream-profile').addEventListener('change', () => {
  state.selectedProfile = $('stream-profile').value;
  $('stream-profile-description').textContent = state.streamProfiles.find((item) => item.id === state.selectedProfile)?.description || '';
});
$('play').addEventListener('click', () => {
  if (!state.run || isRunning(state.run)) return;
  if (state.cursor >= state.run.duration_ms) state.cursor = 0;
  state.playing = !state.playing; state.lastFrame = 0; render();
});
$('timeline').addEventListener('input', () => { if (!isRunning(state.run)) { state.playing = false; state.cursor = Number($('timeline').value); render(); } });
$('sensor-filter').addEventListener('change', () => { state.sensorFilter = $('sensor-filter').value; render(); });
$('event-filter').addEventListener('change', () => { state.eventFilter = $('event-filter').value; renderEvents(); });
$('refresh').addEventListener('click', refresh);
$('export').addEventListener('click', (event) => { if (!state.run || isRunning(state.run)) event.preventDefault(); });
function frame(now) {
  if (state.playing && state.run && !isRunning(state.run)) {
    if (state.lastFrame) {
      state.cursor = Math.min(state.run.duration_ms, state.cursor + Math.min(now-state.lastFrame,250) * Number($('speed').value));
      if (state.cursor >= state.run.duration_ms) state.playing = false;
      if (!isTrial(state.run) || now - state.lastRender >= 100 || !state.playing) {
        render(); state.lastRender = now;
      }
    }
    state.lastFrame = now;
  } else state.lastFrame = 0;
  requestAnimationFrame(frame);
}
refresh(); requestAnimationFrame(frame);
window.addEventListener('resize', renderChart);
