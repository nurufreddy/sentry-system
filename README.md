# Sentry Project

C++17 monitoring engine with timestamped simulation, sensor health tracking, and a Python-backed session dashboard.

Sentry maintains independent state for each sensor, detects sustained proximity, and records alert and health transitions. Replay scenarios and streaming simulations use the same monitoring engine. The local service stores sessions in SQLite, displays streaming events as they arrive, and retains them for playback and CSV export.

## Capabilities

- **Duration-based alerts:** configurable distance boundaries, observation duration, and maximum sample gaps.
- **Sensor health:** invalid measurements, startup silence, missing inputs, and recovery, with explicit unknown zone state when observations become stale.
- **Independent sensor settings:** expected-sensor registration and per-sensor configuration, with automatic discovery of additional IDs.
- **Repeatable simulation:** timestamped replay files and selectable, validated streaming profiles running on a shared monotonic clock.
- **Streaming event logs:** optional CSV output with actual event timestamps and protection against overwriting existing files.
- **Live simulated sessions:** select, start, and stop finite stream profiles from the dashboard, with ordered persistence, explicit completion/failure states, and recovery of interrupted session history.
- **Session review:** persistent history, event filters, playback controls, distance charts, and complete-session CSV export.
- **Automated checks:** C++ state-transition and adapter checks, CLI tests, and HTTP/service integration tests.

## Quick start

Requires macOS or Linux, a C++17 compiler, Make, and Python 3 with SQLite support. The streaming executable uses POSIX file APIs for exclusive log creation. The service uses the Python standard library; the dashboard uses HTML, CSS, and JavaScript without a package installation step.

Run from the repository root:

```bash
make
make test
make dashboard
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765), choose **Two-sensor stream** or **Fault and recovery**, then select **Start live simulation**. Events are saved while the finite profile runs; **Stop simulation** ends it early and retains recorded events. After it ends, reopen the session for playback or CSV export.

For a recorded scenario, select an example and choose **Run scenario**. The service executes the C++ replay and opens its saved playback. Stop the service with **Ctrl+C**. Local history is stored in `build/sentry.sqlite3` and retained across restarts.

The default compiler is Clang. To use GCC, pass `CXX=g++` to Make, for example `make CXX=g++ test`.

### Streaming simulation

```bash
make stream-demo
./build/stream_demo --profile data/stream_profiles/fault_recovery.conf
```

The default north/south profile demonstrates startup silence, recovery, sustained proximity, and clearance. The file profile demonstrates an invalid reading interrupting detection before recovery and a later alert. Both are simulated. After all sequences finish, the monitor checks silence until each sensor becomes Missing. Output timestamps depend on operating-system scheduling.

To save the same events to a new CSV while retaining terminal output:

```bash
make build/stream_demo
./build/stream_demo --events build/stream-events.csv
```

Choose a fresh filename for each run; existing paths are refused. The log includes startup silence, recovery, alert transitions, and final Missing events when emitted by the monitor. This command runs independently of the dashboard. To save a stream in session history, start it from the dashboard; importing standalone CSV files is not supported.

### Replay and export

```bash
make replay
make registered-replay
make recovery-replay
./build/sentry --replay data/timestamped_replay.txt --events build/events.csv
```

Choose a new CSV path for each export; existing files are refused. See the [reference](docs/REFERENCE.md) for all commands, configuration settings, and input formats.

## Architecture

The C++ core owns measurement validation, sensor state, and event generation. The Python service owns replay and streaming processes, stores their events and configuration metadata, and serves the browser API. The dashboard renders saved engine events without generating detections. While a stream runs, its display follows the latest persisted event timestamp.

| Path | Responsibility |
| --- | --- |
| [`cpp/`](cpp/) | Monitoring engine, input adapters, replay parser, CLI, and C++ checks |
| [`python/sentry_server.py`](python/sentry_server.py) | Loopback HTTP service, replay execution, and SQLite persistence |
| [`python/sentry_stream.py`](python/sentry_stream.py) | Streaming process lifecycle, event ingestion, and shutdown |
| [`web/`](web/) | Live simulation controls, session playback, sensor cards, distance charts, and event filters |
| [`data/`](data/) | Simulation scenarios and configuration |
| [`tests/`](tests/) | CLI and HTTP/service integration tests |
| [`.github/workflows/ci.yml`](.github/workflows/ci.yml) | Make-based build and test workflow on Ubuntu |

## Scope

This is a local simulation prototype. Physical sensors, object classification, position tracking, sensor fusion, and connected stations are not implemented. Kilometer-scale scenario values are synthetic inputs and do not establish hardware detection range.

The HTTP service binds to loopback and has no user authentication or production deployment support. The monitor is single-threaded; callers serialize sensor updates and clock checks. Distance plots represent measurements, not object positions.

## Documentation

- [Architecture](docs/ARCHITECTURE.md): components, data flow, and system boundaries.
- [Reference](docs/REFERENCE.md): CLI, replay format, configuration, adapter contracts, event schema, and local API.
- [Roadmap](docs/ROADMAP.md): planned work and completion criteria.
