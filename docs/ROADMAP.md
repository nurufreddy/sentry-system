# Roadmap

Sentry currently provides a local simulation platform for distance-based monitoring. Development proceeds through observable integration milestones, with physical performance evaluated separately from software behavior.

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

### 1. Integrate one physical sensor

Define the first measurement use case and select a device against it. Required inputs include the observed target or phenomenon, operating environment, useful distance range, sampling rate, acceptable delay, and expected errors.

Completion criteria:

- Verify the serial runner and decoder with actual LW20/C firmware, cabling, power, and known distances. The pseudo-terminal checks establish software behavior only.
- Collect real measurements through the serial runner and import the saved events into dashboard history with the actual configuration and trial notes.
- Exercise disconnect/reconnect behavior and distinguish invalid measurements from absent readings.
- Record controlled trials with a reference measurement and documented conditions.

Device selection and integration effort depend on the agreed requirements. Synthetic configuration values are not hardware acceptance criteria.

### 2. Validate the integrated prototype

Establish measured operating limits before expanding the system.

Completion criteria:

- Document repeatable trial procedures and acceptance thresholds for the chosen use case.
- Measure detection errors, false alerts, end-to-end delay, and availability across representative conditions.
- Run extended sessions and process/device failure tests.
- Publish results with the tested configuration, limitations, and unresolved failure cases.

## Subsequent work

| Area | Prerequisite |
| --- | --- |
| Object recognition | Suitable imagery or other classification inputs, labeled evaluation data, and a defined task |
| Position and object tracking | Measurements with sufficient position or bearing information, uncertainty estimates, and track evaluation criteria |
| Multi-sensor fusion | Compatible coordinate frames, clock alignment, calibration, and independently validated measurements |
| Connected monitoring stations | A network model, authenticated communication, delivery and retry rules, and behavior during disconnection |
| Operational deployment | Access control, installation and upgrade procedures, backup/recovery, observability, and capacity testing |

These areas require additional data models and validation; distance-only monitoring does not establish their performance. Priorities beyond the integrated prototype will follow trial results and the first deployment requirements.

See the [architecture](ARCHITECTURE.md) for current boundaries and the [reference](REFERENCE.md) for available interfaces.
