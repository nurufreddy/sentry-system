# Roadmap

Sentry currently provides a local simulation platform for distance-based monitoring. Development proceeds through observable integration milestones, with physical performance evaluated separately from software behavior.

## Direction

Sentry is developed as an evidence-first perimeter sensing system. Each capability must preserve three properties:

- **Explainable alerts:** an alert can be traced from saved data to the measurements that satisfied its rule, the effective configuration, and the sensor health around it.
- **Recorded blind time:** periods when a sensor cannot establish zone status because input is invalid, stale, or missing are retained and reported, never treated as a clear zone.
- **Measured claims:** statements about detection, false alerts, delay, and availability come from trials with independent reference labels, documented conditions, and stated sample sizes or observation time.

Derived views such as incidents, evaluation reports, and review labels never modify engine events. Tracking, fusion, and connected stations follow the same rule: each is added together with the evidence and evaluation needed to judge it.

## Current capabilities

- A C++ monitoring engine with per-sensor settings, sustained-proximity alerts, measurement validation, missing-input detection, and recovery.
- Explicit expected-sensor registration and timestamped replay, including clock ticks without measurements.
- Two configurable simulated sources sharing a monotonic clock, with independent state and bounded observation after input ends.
- A validated profile format with selectable two-sensor and fault/recovery streaming examples.
- An LW20/C ASCII reply mock with fragmented/corrupt input, simulated disconnects, lost-signal normalization, and a virtual one-minute continuity check.
- A POSIX LW20/C serial trial runner that sends the documented query, timestamps replies with a monotonic clock, retries a disconnected port, and saves standalone CSV history; verified with a pseudo-terminal only.
- Operator target-interval labeling in the live runner, producing a separate reference CSV on the same monotonic session clock for later evaluation.
- A ground-truth report that matches alert starts to labeled intervals in session milliseconds.
- Validated LW20 CSV import into dashboard history, with supplied monitor configuration, source labels, notes, and content hashes.
- Saved dashboard evaluations of imported LW20 recordings against independent target-present intervals, with reference labels, report history, and JSON download.
- Replay and streaming CSV event export, including refusal to overwrite existing logs and failure reporting for streaming log creation and output.
- Service-owned streaming sessions with start/stop controls, ordered incremental persistence, completion/failure states, and interrupted-session recovery.
- A local Python API, SQLite session history, live simulated events, and browser playback with distance charts and event filters.
- Automated engine, CLI, and service checks, plus a repository CI workflow.

The browser can select a finite simulation, follow its persisted events, stop it early, and reopen the saved result. Recorded replay sessions and the LW20/C protocol mock are available from the dashboard. The serial runner runs from the CLI and creates a standalone CSV that can be imported with its complete configuration and notes. Imported physical-trial labels are user declared. Physical-device validation, live hardware controls in the dashboard, object recognition, tracking, fusion, and connected stations are not yet implemented.

## Completed integration milestone

### Configure streaming scenarios

The built-in north/south profile and a file-backed fault/recovery profile exercise the same engine, service lifecycle, and dashboard. File profiles can change source IDs, finite reading sequences, timing, and monitor settings without C++ edits. The service snapshots the selected file and exposes only listed profiles.

Implemented checks:

- Profile IDs, sensor IDs, source sequences, timing, and monitor settings have explicit units and finite bounds.
- The whole profile is validated before event-log or session creation; execution and saved metadata use the same snapshot.
- The examples cover startup silence, invalid measurements, recovery, and sustained proximity.
- Existing stop, failure, concurrency, recovery, and persistence behavior remains under automated checks.
- Saved sessions retain the selected profile ID, effective settings, and source schedules; old sessions remain readable.

## Planned milestones

Physical sensor validation takes priority whenever hardware is available. Incident review and camera evidence do not depend on the sensor and can proceed while it is unavailable.

### 1. Incident review

Present each alert as a reviewable incident derived from saved history, without changing engine output.

Completion criteria:

- A versioned rule derives per-sensor incidents from saved events: the start of the qualifying in-zone interval, alert start, and either alert clearance or an explicit unresolved state, such as active at session end or sensor information lost while active.
- Each incident lists the measurements that satisfied the alert rule, health transitions during the incident, and the effective sensor configuration.
- A per-sensor coverage timeline shows intervals with unknown zone status and the session's total blind time.
- The dashboard lists incidents and opens each at its playback position. For imported trials with saved reports, the matching reference interval and delay are shown.
- Replay, streaming, and imported sessions are supported, including existing history.
- Operator review labels, such as intended target, other object, environmental cause, sensor fault, or unknown, are stored separately as user declarations and do not alter events or reports.

### 2. Integrate one physical sensor

Define the first measurement use case and select a device against it. Required inputs include the observed target or phenomenon, operating environment, useful distance range, sampling rate, acceptable delay, and expected errors.

Completion criteria:

- Verify the serial runner and decoder with actual LW20/C firmware, cabling, power, and known distances. The pseudo-terminal checks establish software behavior only.
- Collect real measurements through the serial runner and import the saved events into dashboard history with the actual configuration and trial notes.
- Use a trial geometry in which an empty zone still produces valid outside readings: a level beam, a fixed backstop beyond the zone and within the accepted range, and a target placed on the beam line. Without a return, the sensor reports lost signal; the monitor treats that as an invalid measurement with unknown zone status, so an active alert cannot clear.
- Record the mount height, beam tilt, backstop distance, and target size and surface with each trial.
- Exercise disconnection, window occlusion, and backstop removal, and distinguish invalid measurements from absent readings.
- Record controlled trials with a reference measurement and documented conditions. Keypress reference labels include human reaction time; report their timing uncertainty alongside any measured delay.

Device selection and integration effort depend on the agreed requirements. Synthetic configuration values are not hardware acceptance criteria.

### 3. Synchronized camera evidence

Add one fixed camera aligned with the sensor's measurement path as an evidence and reference source, not as a detector.

Completion criteria:

- Frames are retained from a continuously refreshed buffer so incident evidence can include the interval before an alert starts.
- Frame times are mapped to the session clock with a recorded offset, and capture delay is measured, for example by filming a display of the session clock.
- Evidence files are stored locally with content hashes, linked to incidents, and labeled with their source. Sessions without a camera never receive placeholder imagery.
- Capture is off unless configured, records no audio, and applies a retention limit.
- Frame-derived reference intervals can be used for evaluation where the target is visible.

### 4. Validate the integrated prototype

Establish measured operating limits before expanding the system.

Completion criteria:

- Document repeatable trial procedures and acceptance thresholds for the chosen use case.
- Support multi-hour recordings. At 10 readings per second, one hour produces about 36,000 events, close to the current 40,000-row import limit.
- Measure detection by target distance, false alerts per hour of empty-zone observation, end-to-end delay, and availability, each with its sample size or observation time. With no observed false alerts, a 95% upper bound below one per day requires roughly 72 hours of observation.
- Run extended sessions and process/device failure tests.
- Publish results with the tested configuration, limitations, and unresolved failure cases.

## Subsequent work

| Area | Prerequisite |
| --- | --- |
| Object recognition | Suitable imagery or other classification inputs, labeled evaluation data, and a defined task |
| Position and object tracking | Measurements with sufficient position or bearing information, such as a second, position-capable sensor; uncertainty estimates; and track evaluation criteria |
| Multi-sensor fusion | Compatible coordinate frames, clock alignment, calibration, and independently validated measurements |
| Operator notifications | A measured false-alert rate for the deployed configuration, incident evidence, and a policy for images sent off the device |
| Connected monitoring stations | A network model, authenticated communication, delivery and retry rules, and behavior during disconnection |
| Operational deployment | Access control, installation and upgrade procedures, backup/recovery, observability, and capacity testing |

These areas require additional data models and validation; distance-only monitoring does not establish their performance. Priorities beyond the integrated prototype will follow trial results and the first deployment requirements.

## Build and integration boundaries

Sentry concentrates on monitoring decisions, sensor health, evidence, and evaluation. Adjacent needs are integration candidates once a requirement calls for them:

| Need | Approach |
| --- | --- |
| Continuous video recording and review | Integrate a network video recorder such as [Frigate](https://github.com/blakeblackshear/frigate) instead of building one. Its event-creation API assigns the time of receipt, so the offset to the session clock must be recorded. |
| Push notifications | Send through an existing service such as [ntfy](https://github.com/binwiederhier/ntfy) after false-alert rates are measured. |
| Tracking and fusion algorithms | Use the [Stone Soup](https://github.com/dstl/Stone-Soup) framework and its track metrics as a reference before implementing tracking in the engine. |
| Low-power links between stations | Evaluate LoRa mesh firmware such as [Meshtastic](https://github.com/meshtastic/firmware), whose detection-sensor module also sends periodic state messages that can serve as station heartbeats. |

See the [architecture](ARCHITECTURE.md) for current boundaries and the [reference](REFERENCE.md) for available interfaces.
