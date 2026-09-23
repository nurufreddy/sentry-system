# Sentry System

A C++17 monitoring engine with timestamped simulation, sensor health tracking, and a Python-backed session dashboard.

Sentry maintains independent state for each sensor, detects sustained proximity, and records alert and health transitions. Replay scenarios exercise the same engine used by the streaming simulator; completed replay sessions are stored in SQLite for browser playback and CSV export.

## Capabilities

- **Duration-based alerts:** configurable distance boundaries, observation duration, and maximum sample gaps.
- **Sensor health:** invalid measurements, startup silence, missing inputs, and recovery, with explicit unknown zone state when observations become stale.
- **Independent sensor settings:** expected-sensor registration and per-sensor configuration, with automatic discovery of additional IDs.
- **Repeatable simulation:** timestamped replay files and two configurable simulated sources running on a shared monotonic clock.
- **Streaming event logs:** optional CSV output with actual event timestamps and protection against overwriting existing files.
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

Open [http://127.0.0.1:8765](http://127.0.0.1:8765), select a scenario, and choose **Run scenario**. The service executes the C++ replay, saves the session, and opens its recorded playback. Stop the service with **Ctrl+C**. Local history is stored in `build/sentry.sqlite3` and retained across restarts.

The default compiler is Clang. To use GCC, pass `CXX=g++` to Make, for example `make CXX=g++ test`.

### Streaming simulation

```bash
make stream-demo
```

Two simulated sensors report independently. North demonstrates startup silence, recovery, a sustained proximity alert, and clearance; south reports outside readings. After both sequences finish, the monitor continues checking silence until each sensor becomes Missing. Output timestamps depend on operating-system scheduling.

To save the same events to a new CSV while retaining terminal output:

```bash
make build/stream_demo
./build/stream_demo --events build/stream-events.csv
```

Choose a fresh filename for each run; existing paths are refused. The log includes startup silence, recovery, alert transitions, and final Missing events when emitted by the monitor. The dashboard displays completed replay sessions; it does not yet import streaming CSV files or display live streams.

### Replay and export

```bash
make replay
make registered-replay
make recovery-replay
./build/sentry --replay data/timestamped_replay.txt --events build/events.csv
```

Choose a new CSV path for each export; existing files are refused. See the [reference](docs/REFERENCE.md) for all commands, configuration settings, and input formats.

## Architecture

The C++ core owns measurement validation, sensor state, and event generation. The Python service runs the replay executable, stores its results and configuration metadata, and serves the browser API. The dashboard renders the recorded state without generating detections.

| Path | Responsibility |
| --- | --- |
| [`cpp/`](cpp/) | Monitoring engine, input adapters, replay parser, CLI, and C++ checks |
| [`python/sentry_server.py`](python/sentry_server.py) | Loopback HTTP service, replay execution, and SQLite persistence |
| [`web/`](web/) | Session playback, sensor cards, distance charts, and event filters |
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
