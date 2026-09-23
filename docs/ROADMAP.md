# Roadmap

Sentry currently provides a local simulation platform for distance-based monitoring. Development proceeds through observable integration milestones, with physical performance evaluated separately from software behavior.

## Current capabilities

- A C++ monitoring engine with per-sensor settings, sustained-proximity alerts, measurement validation, missing-input detection, and recovery.
- Explicit expected-sensor registration and timestamped replay, including clock ticks without measurements.
- Two configurable simulated sources sharing a monotonic clock, with independent state and bounded observation after input ends.
- Structured replay event export, a local Python API, SQLite session history, and browser playback with distance charts and event filters.
- Automated engine, CLI, and service checks, plus a repository CI workflow.

The streaming executable currently reports to the terminal. The browser shows completed replay sessions. Physical sensors, object recognition, tracking, fusion, and connected stations are not yet implemented.

## Planned milestones

### 1. Persist streaming events

Add command-line CSV output to the streaming executable using the existing event schema.

Completion criteria:

- Preserve event ordering and actual session timestamps, including startup silence, recovery, alert transitions, and final Missing events.
- Refuse to overwrite an existing output file.
- Report output failures clearly and return a failure exit status.
- Verify that saved events match emitted monitor events and remain readable by the existing event parser.

### 2. Integrate local streaming sessions

Connect a running simulation to the service, persistent history, and browser. Define the session lifecycle before adding a live display.

Completion criteria:

- Support explicit start and stop operations and distinguish running, completed, and failed sessions.
- Retain ordered events and effective configuration as a session progresses, with a documented recovery policy for interrupted writes or processes.
- Display engine events as they arrive without recreating monitoring decisions in the browser.
- Handle browser disconnection and reconnection, process termination, and concurrent-start requests predictably.
- Reopen the recorded session after execution ends and after the service restarts.

### 3. Integrate one physical sensor

Define the first measurement use case and select a device against it. Required inputs include the observed target or phenomenon, operating environment, useful distance range, sampling rate, acceptable delay, and expected errors.

Completion criteria:

- Implement one device adapter with explicit units, timestamp conversion, calibration assumptions, and transport error handling.
- Pass real measurements through the existing monitor, event history, and display.
- Exercise disconnect/reconnect behavior and distinguish invalid measurements from absent readings.
- Record controlled trials with a reference measurement and documented conditions.

Device selection and integration effort depend on the agreed requirements. Synthetic configuration values are not hardware acceptance criteria.

### 4. Validate the integrated prototype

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
