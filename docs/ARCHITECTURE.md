# Architecture

Sentry separates measurement input, monitoring decisions, and presentation. The C++ monitor owns sensor state and emits structured events. The Python service stores completed replay sessions, and the browser displays those results.

The current system processes simulated distance measurements. Physical sensor integration, object tracking, and distributed operation are planned work.

## Execution paths

```mermaid
flowchart LR
    subgraph Replay[Recorded scenario sessions]
        Files[Replay and configuration files] --> Engine[C++ replay and Monitor]
        Engine --> CSV[Event CSV]
        CSV --> Service[Python service]
        Service <--> History[(SQLite history)]
        Service <--> Browser[Browser playback]
    end
    subgraph Streaming[Standalone streaming simulation]
        Sources[SimulatedSensor sources] --> Loop[Shared-clock polling loop]
        Loop --> Core[C++ Monitor]
        Core --> Terminal[Terminal events]
        Core --> StreamCSV[Optional event CSV]
    end
```

The Python service starts the replay executable when a browser requests a scenario. The replay completes before the service saves and returns its events. Browser playback then advances through the recorded session; its playback clock does not control the engine.

The streaming executable polls two simulated sources using elapsed time from `std::chrono::steady_clock`. It calls the same `Monitor` implementation directly and writes events to the terminal. Optional CSV logging records those events through the same serializers used by replay. The streaming executable has no connection to the service, database, or browser, and the dashboard does not yet import its CSV logs.

## Components

| Component | Responsibility |
| --- | --- |
| [`cpp/sensor_reading.h`](../cpp/sensor_reading.h) | Measurement structure: sensor ID, session timestamp, distance, and validity |
| [`cpp/monitor.h`](../cpp/monitor.h), [`cpp/monitor.cpp`](../cpp/monitor.cpp) | Registration, per-sensor configuration and state, elapsed-time detection, health transitions, and events |
| [`cpp/replay.cpp`](../cpp/replay.cpp) | Replay/configuration parsing and event serialization |
| [`cpp/main.cpp`](../cpp/main.cpp) | CLI argument handling, replay execution, and compatibility input mode |
| [`cpp/simulated_sensor.cpp`](../cpp/simulated_sensor.cpp) | Configurable, nonblocking simulated measurement source |
| [`cpp/stream_demo.cpp`](../cpp/stream_demo.cpp) | Shared monotonic clock, serialized polling, observation after sources finish, and optional event logging |
| [`python/sentry_server.py`](../python/sentry_server.py) | Scenario execution, snapshots, SQLite persistence, and local HTTP API |
| [`web/`](../web/) | Recorded-session playback, sensor state display, distance charts, and event filtering |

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

- All engine timestamps are nonnegative integer milliseconds from one session origin. Calendar timestamps are used only for saved-session creation metadata.
- Session time cannot move backward. Different sensors can report at the same timestamp, while each sensor's reading timestamps must strictly increase.
- Rejected readings do not advance the clock, refresh health, or change alert state.
- The monitor is single-threaded. Callers must serialize registration, reading delivery, and time advancement.
- Replay advances time through timestamped records and explicit `TICK` records. End of input does not add elapsed time.
- Streaming uses one caller-owned steady clock. Missing events carry the timestamp of the check that observed the timeout, which may be later than the threshold.

The simulated adapter owns a copy of its sequence and timing configuration. `poll(elapsedMs)` returns at most one measurement at the actual poll time. A late call does not produce a burst of backdated readings. The next interval starts from the actual delivery time.

An empty poll result means no measurement is available. `finished()` reports sequence exhaustion; neither result assigns sensor health. The caller continues advancing the monitor during silence. The streaming demo observes one additional missing timeout after both sources finish, allowing each sensor's final silence transition to be reported.

Future device adapters can supply `SensorReading` values at this boundary. There is currently no hardware driver or shared abstract adapter interface. Transport handling, clock conversion, and device-specific calibration must be defined for each integration; measurement validation and alert decisions remain in the monitor.

## Persistence and provenance

Standalone streaming logs are created exclusively at a new path before monitoring begins. The CSV records engine events from both reading processing and clock checks in their emitted order; terminal progress messages are excluded. Creation, write, and close failures stop the run with a failure status. A partial file may remain after an I/O failure, and power-loss durability is not guaranteed. These files contain event history only, without the configuration and provenance metadata of a service-managed session.

For each requested scenario, the service copies the replay input, optional configuration and sensor registry, and executable into a temporary directory. It runs that executable against those inputs and accepts only successful replays with the expected event schema.

SQLite stores the completed session and ordered events in one transaction. Metadata includes effective global and per-sensor settings, session duration, counts, and SHA-256 hashes of the replay, executable, and optional registry. A final clock tick contributes to session duration even when it emits no event. Successful sessions may contain zero events.

Temporary snapshots are removed after execution. The database retains results and provenance metadata, not the original input or executable archive. Hashes identify the inputs used; they do not make the history tamper-proof or sufficient by itself to reproduce the original execution.

The default database is `build/sentry.sqlite3`. Schema migrations preserve existing history, and older sessions fall back to their stored global configuration. The list API returns the newest 100 sessions; older sessions remain addressable by ID.

## Presentation and deployment boundary

The browser displays stored C++ events and distance observations. It marks measurements stale based on their age and the saved sensor configuration. It does not generate Missing, recovery, or alert transitions. Distance charts do not imply object location or bearing.

The HTTP service binds to loopback, validates local Host headers, rejects cross-origin writes, and exposes only predefined scenarios. Replay execution is limited to one request at a time. The service has no user authentication or supported public deployment configuration.

The current configuration ranges, including synthetic kilometer-scale scenarios, exercise software behavior. Detection range, accuracy, and environmental reliability require physical measurements and controlled validation.

See the [reference](REFERENCE.md) for commands and formats, and the [roadmap](ROADMAP.md) for planned integrations.
