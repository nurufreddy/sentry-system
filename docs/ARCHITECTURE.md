# Architecture

Sentry separates measurement input, monitoring decisions, and presentation. The C++ monitor owns sensor state and emits structured events. The Python service persists replay results and running simulation events; the browser displays those saved results.

The current system processes simulated distance measurements. Physical sensor integration, object tracking, and distributed operation are planned work.

## Execution paths

```mermaid
flowchart LR
    subgraph Replay[Recorded scenario sessions]
        Files[Replay and configuration files] --> Engine[C++ replay and Monitor]
        Engine --> CSV[Event CSV]
        CSV --> Service[Python service]
    end
    subgraph Streaming[Streaming simulation]
        Sources[SimulatedSensor sources] --> Loop[Shared-clock polling loop]
        Loop --> Core[C++ Monitor]
        Core --> Terminal[Terminal events]
        Core --> StreamCSV[Optional event CSV]
        StreamCSV --> Manager[Python stream manager]
    end
    MockBytes[LW20/C ASCII reply fixture] --> Decoder[LW20/C decoder]
    Decoder --> MockMonitor[C++ Monitor]
    MockMonitor --> MockCSV[Standalone event CSV]
    Manager --> History[(SQLite history)]
    Service <--> History
    Browser[Browser live view and playback] <--> Service
    Service --> Manager
```

The Python service starts the replay executable when a browser requests a scenario. The replay completes before the service saves and returns its events. Browser playback then advances through the recorded session; its playback clock does not control the engine.

The streaming executable polls two simulated sources using elapsed time from `std::chrono::steady_clock`. It calls the same `Monitor` implementation directly and writes events through the same CSV serializers used by replay. It can run independently with terminal output and optional CSV logging, or as a child of the service with CSV logging enabled.

For a service-owned stream, the manager reads complete CSV records as they arrive, validates them, and appends ordered events to SQLite. The browser polls the API to display that committed history while the process runs. Browser requests control start and stop; browser clocks do not advance the monitor.

## Components

| Component | Responsibility |
| --- | --- |
| [`cpp/sensor_reading.h`](../cpp/sensor_reading.h) | Measurement structure: sensor ID, session timestamp, distance, and validity |
| [`cpp/monitor.h`](../cpp/monitor.h), [`cpp/monitor.cpp`](../cpp/monitor.cpp) | Registration, per-sensor configuration and state, elapsed-time detection, health transitions, and events |
| [`cpp/replay.cpp`](../cpp/replay.cpp) | Replay/configuration parsing and event serialization |
| [`cpp/main.cpp`](../cpp/main.cpp) | CLI argument handling, replay execution, and compatibility input mode |
| [`cpp/simulated_sensor.cpp`](../cpp/simulated_sensor.cpp) | Configurable, nonblocking simulated measurement source |
| [`cpp/lw20_ascii.cpp`](../cpp/lw20_ascii.cpp), [`cpp/lw20_mock.cpp`](../cpp/lw20_mock.cpp) | Incremental LW20/C ASCII reply decoding and bounded virtual byte-fragment replay |
| [`cpp/stream_demo.cpp`](../cpp/stream_demo.cpp) | Shared monotonic clock, simulation descriptor, serialized polling, event logging, and signal-driven shutdown |
| [`python/trial_report.py`](../python/trial_report.py) | Compare saved engine alert starts with independently labeled target intervals |
| [`python/sentry_server.py`](../python/sentry_server.py) | Scenario execution, snapshots, SQLite persistence, and local HTTP API |
| [`python/sentry_stream.py`](../python/sentry_stream.py) | Stream ownership, executable snapshots, incremental ingestion, stop requests, and process cleanup |
| [`web/`](../web/) | Streaming controls, saved-session playback, sensor state display, distance charts, and event filtering |

## Monitoring model

Each sensor has independent settings and state. An explicit registration establishes when silence tracking begins without creating a measurement. Replay also discovers previously unregistered sensor IDs using the monitor's default settings.

Four fields describe different aspects of an observation:

| Field | Meaning |
| --- | --- |
| Measurement validity | Whether the distance is finite and within the sensor's configured range |
| Sensor health | `UNKNOWN`, `HEALTHY`, `INVALID`, or `MISSING` |
| Zone status | `UNKNOWN`, `INSIDE`, or `OUTSIDE` |
| Alert state | Whether a sustained-proximity alert is active |

The first valid inside reading begins a pending detection interval. A later valid inside reading starts an alert once that interval reaches `requiredDurationMs`, provided no intervening gap exceeded `maxSampleGapMs`. This is an inference from suitably spaced observations, not a measurement of uninterrupted physical presence.

A valid outside reading clears an alert. Invalid measurements and silence reset a pending interval and make the zone unknown, but preserve an active alert. Loss of sensor information cannot establish that the zone is clear.

`advanceTime()` checks silence independently of input delivery. A gap greater than `maxSampleGapMs` makes the zone unknown; a gap at least `missingAfterMs` emits one Missing event per missing episode. A subsequent valid reading emits a recovery event followed by the relevant observation or alert event.

## Time and input contract

- All engine timestamps are nonnegative integer milliseconds from one session origin. Calendar timestamps describe session creation and stream termination metadata.
- Session time cannot move backward. Different sensors can report at the same timestamp, while each sensor's reading timestamps must strictly increase.
- Rejected readings do not advance the clock, refresh health, or change alert state.
- The monitor is single-threaded. Callers must serialize registration, reading delivery, and time advancement.
- Replay advances time through timestamped records and explicit `TICK` records. End of input does not add elapsed time.
- Streaming uses one caller-owned steady clock. Missing events carry the timestamp of the check that observed the timeout, which may be later than the threshold.

The simulated adapter owns a copy of its sequence and timing configuration. `poll(elapsedMs)` returns at most one measurement at the actual poll time. A late call does not produce a burst of backdated readings. The next interval starts from the actual delivery time.

An empty poll result means no measurement is available. `finished()` reports sequence exhaustion; neither result assigns sensor health. The caller continues advancing the monitor during silence. The streaming demo observes one additional missing timeout after both sources finish, allowing each sensor's final silence transition to be reported.

The LW20/C decoder accepts fragments of the documented `?LDF` ASCII reply and produces a `SensorReading` only for a complete, well-formed line. It retains no incomplete reply across a simulated disconnect. The virtual fixture drives its clock in integer milliseconds and exercises the real monitor without waiting for wall time. A coalesced byte chunk supplies its latest complete measurement at the chunk's receipt timestamp. LightWare's `-1` and `230` lost-signal values are normalized to `-1` so a wide monitor configuration cannot mistake `230` for a valid target distance. The monitor still owns validity and alert decisions.

The standalone `lw20_live` runner opens a POSIX TTY at 115200 8N1, sends `?LDF` queries, timestamps complete replies from one monotonic session origin, and feeds the same decoder and monitor. It keeps checking silence when the port is lost, discards partial replies, and retries that port path. With `--truth`, the same process polls operator target-enter/target-exit commands and writes completed intervals using that exact session clock. Labels remain independent input and never create monitor events. Invalid command order creates no interval, and an interval without an end label is discarded at shutdown. This path has pseudo-terminal tests but no physical-device or calibration validation. It writes standalone event/reference CSVs; the dashboard's **LW20/C protocol mock** remains a virtual recorded scenario and does not ingest a live hardware session.

## Persistence and provenance

LW20 trial import accepts event CSV text, a complete six-setting monitor configuration, a title, a declared source, and notes. The entire payload is validated before one SQLite transaction writes the metadata and ordered events. The nullable `trial_json` column is added without deleting existing sessions; replay and streaming metadata retain their old shape. Importing does not run a detector or recreate measurements. The dashboard displays the saved event history using the existing playback and export paths.

Imported runs keep hashes of the exact submitted CSV and configuration text, the original configuration text, and trial notes. Their `engine_hash` is empty because the producing executable is unknown; the installed executable is not substituted. The source label is a user declaration, including for physical trials. These hashes identify submitted content, not hardware origin, calibration, accuracy, or trustworthy labeling. Event CSV exports preserve parsed field values but may normalize quoting and line endings. A run's import time and final event timestamp do not establish the wall-clock time or full duration of the original trial.

Imported recordings can have immutable evaluation reports in a separate `trial_reports` table keyed to the recording. `sentry_evaluation.py` validates bounded reference intervals before reusing the existing `trial_report.evaluate` alert-start matcher. Each saved report retains the exact reference CSV and hash, parsed intervals, algorithm version, results, and recording source/configuration hashes. A transaction enforces the per-recording report limit and saves the complete report; evaluation never edits the recording or its events. Old history remains readable when the report table is first created.

Standalone streaming logs are created exclusively at a new path before monitoring begins. The CSV records engine events from both reading processing and clock checks in their emitted order; terminal progress messages are excluded. Creation, write, and close failures stop the run with a failure status. A partial file may remain after an I/O failure, and power-loss durability is not guaranteed. These files contain event history only, without the configuration and provenance metadata of a service-managed session.

For each requested replay, the service copies the replay input, optional configuration and sensor registry, and executable into a temporary directory. It runs that executable against those inputs and accepts only successful replays with the expected event schema.

SQLite stores the completed session and ordered events in one transaction. Metadata includes effective global and per-sensor settings, session duration, counts, and SHA-256 hashes of the replay, executable, and optional registry. A final clock tick contributes to session duration even when it emits no event. Successful sessions may contain zero events.

A streaming session snapshots the streaming executable and any selected profile file, then invokes the copies with `--describe`. The JSON descriptor and executable are hashed, and the validated descriptor supplies the saved monitor settings, registered sensors, and source schedules. Description and execution use the same profile snapshot. The service accepts only its listed `two-sensor` and `fault-recovery` profiles; requests cannot supply paths or custom files.

The stream is stored as `running` before the worker starts. Every accepted event and its updated session counts are committed together. Reads use a transaction so metadata and events describe the same committed prefix. Stream `duration_ms` is the latest saved event timestamp, not wall-clock runtime. On successful process completion the status becomes `completed`; a graceful early stop becomes `stopped`; an engine, parsing, timeout, or storage-path failure is reported as `failed` when finalization can be persisted. Events committed before a failure remain available.

Temporary snapshots are removed after execution. The database retains results and provenance metadata, not the original input or executable archive. Hashes identify the inputs used; they do not make the history tamper-proof or sufficient by itself to reproduce the original execution.

The default database is `build/sentry.sqlite3`. Schema migrations preserve existing history, and older sessions fall back to their stored global configuration. The list API returns the newest 100 sessions; older sessions remain addressable by ID.

## Streaming lifecycle and ownership

One replay or stream may execute at a time. A stream holds the shared execution lock until its process has exited and cleanup finishes. A separate advisory file lock, held for the server lifetime beside the resolved database path, prevents a second service from owning the same history file.

A stop request is asynchronous. The manager signals the C++ process, which stops polling and closes its event log. Shutdown does not create a measurement, clear an alert, or force a Missing event. The manager retains complete records and finalizes the session after the child exits; an unresponsive child is terminated and reaped. Normal service shutdown also stops its active stream before releasing ownership.

On startup, after acquiring database ownership, the service marks any previously `running` stream `failed` with an interruption reason. Its committed events remain intact. Interrupted streams are not resumed. This preserves a usable event prefix after an abrupt exit; it does not guarantee recovery of records that had not reached SQLite.

The current finite stream worker polls output approximately every 50 ms, has a 15-second execution limit, and checks a 1 MiB limit on each event and diagnostic file. Profile validation limits source count, readings, and scheduled duration before a run is created. These bounds do not establish real-time scheduling or physical sensor performance.

## Presentation and deployment boundary

The browser displays stored C++ events and distance observations. During a running stream it polls about every 200 ms and follows the latest saved event timestamp; playback controls are enabled after termination. Idle polling discovers an active stream after a page reload, and failed updates leave the last saved state visible while retrying. A disconnected browser does not stop the service-owned process.

The display marks measurements stale based on their age at the selected session timestamp and the saved sensor configuration. It does not generate Missing, recovery, or alert transitions. Distance charts do not imply object location or bearing.

The HTTP service binds to loopback, validates local Host headers, rejects cross-origin writes, and exposes only predefined replay scenarios and listed finite stream profiles. The service has no user authentication or supported public deployment configuration.

The current configuration ranges, including synthetic kilometer-scale scenarios, exercise software behavior. Detection range, accuracy, and environmental reliability require physical measurements and controlled validation.

See the [reference](REFERENCE.md) for commands and formats, and the [roadmap](ROADMAP.md) for planned integrations.
