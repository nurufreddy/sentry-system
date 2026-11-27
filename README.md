# Sentry Project

C++17 monitoring engine with timestamped simulation, sensor health tracking, and a Python-backed session dashboard.

Sentry maintains independent state for each sensor, detects sustained proximity, and records alert and health transitions. Replay scenarios and streaming simulations use the same monitoring engine. The local service stores sessions in SQLite, displays streaming events as they arrive, and retains them for playback and CSV export.

## Capabilities

- **Duration-based alerts:** configurable distance boundaries, observation duration, and maximum sample gaps.
- **Sensor health:** invalid measurements, startup silence, missing inputs, and recovery, with explicit unknown zone state when observations become stale.
- **Independent sensor settings:** expected-sensor registration and per-sensor configuration, with automatic discovery of additional IDs.
- **Repeatable simulation:** timestamped replay files and selectable, validated streaming profiles running on a shared monotonic clock.
- **Protocol mock:** replay byte fragments shaped like LW20/C ASCII distance replies, including corrupt input and a disconnect, through the same C++ monitor.
- **Serial trial runner:** query an LW20/C over a local 115200 8N1 TTY, route replies through the same decoder and monitor, and save events to a new CSV.
- **Streaming event logs:** optional CSV output with actual event timestamps and protection against overwriting existing files.
- **Live simulated sessions:** select, start, and stop finite stream profiles from the dashboard, with ordered persistence, explicit completion/failure states, and recovery of interrupted session history.
- **Session review:** persistent history, event filters, playback controls, distance charts, and complete-session CSV export.
- **Trial import:** validate an LW20 event CSV and its complete monitor configuration, save source labels and trial notes, and reopen the recording in the dashboard.
- **Saved trial reports:** compare imported alert starts with independently supplied target-present intervals and retain the reference labels, results, and content hashes.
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

### LW20/C input mock and trial report

```bash
make lw20-mock
make lw20-report
```

The mock decodes recorded hexadecimal byte chunks that model LightWare's `?LDF` ASCII replies. It shows missing input, recovery, an alert, clearance, and an invalid lost-signal value without a serial device. The dashboard also offers **LW20/C protocol mock** as a saved recorded scenario. The report compares the resulting C++ alert with an independently labeled target interval and should show one matched interval with a 200 ms delay. These commands use a simulated session clock; they do not measure sensor accuracy or runtime latency. The decoder follows the [LW20/C product guide](https://lightwarelidar.com/wp-content/uploads/2025/12/LW20-Product-Guide-V13.4_Corrected.pdf). The serial runner below has been tested with a pseudo-terminal, not a physical device.

### LW20/C serial trial

After connecting the sensor through a compatible USB serial adapter, identify its device path and run:

```bash
make build/lw20_live
python3 python/lw20_capture.py --port /dev/cu.usbserial-XXXX --trial-id bench-001 --notes "indoor target at measured distances"
```

Replace `/dev/cu.usbserial-XXXX` with the actual device path and choose a new trial ID for each run. The launcher creates `build/trials/bench-001/` with the exact configuration copy, event CSV, truth CSV, and a manifest containing timestamps, notes, outcome, and SHA-256 hashes. It refuses to overwrite an existing bundle. The sample configuration accepts 0.2–100 m numeric readings and sets a 5 m monitoring zone; these are software settings, not measured performance. The underlying runner sends `?LDF` every 100 ms and records events using elapsed monotonic milliseconds. It retries a disconnected port at the same path.

Arrange the trial so that an empty zone still returns a valid distance: aim the level beam at a fixed backstop, such as a wall or board, beyond the zone and within the accepted range, and place the target on the beam line. When nothing within range reflects the beam, the sensor reports lost signal. The monitor treats that as an invalid measurement with unknown zone status, so an active alert remains active until a valid outside reading arrives.

Type `s` and Enter when the independently observed target enters, `e` and Enter when it exits, and `q` and Enter to finish. Sensor events and reference intervals use the exact same C++ session clock. An unmatched `e` or duplicate `s` is ignored; an interval still open when the process ends is discarded. Import the bundle's `events.csv` with its `monitor.conf`, then evaluate it with `truth.csv`. The lower-level `build/lw20_live` command remains available for direct use; see the [reference](docs/REFERENCE.md) for serial behavior and limits.

### Import an LW20 recording

To try the importer without hardware, generate an event recording from the C++ protocol mock:

```bash
make
./build/sentry --config data/lw20_mock.conf --lw20-frames data/lw20_mock_frames.txt --events build/lw20-trial-001.csv
make dashboard
```

Choose a fresh CSV filename if that path already exists. In the dashboard's **Import a recorded session** form, enter a title, select **Simulated input**, choose `build/lw20-trial-001.csv` and `data/lw20_mock.conf`, add optional notes, and import. The saved session should contain eleven events, including one alert start, recovery, clearance, and missing readings. Reopen it from session history, use playback and filters, or export the CSV.

For a recording made with `lw20_live`, choose its CSV and the exact complete `.conf` used during that run, such as `data/lw20_live.conf`. Select **Physical device trial (user declared)** only for data collected from a physical device. This label and the supplied configuration are user declarations; importing a file does not verify its origin or establish sensor performance. Imports currently support the single sensor ID `lw20`. The dashboard reads saved events and does not generate new detections from them.

Once an imported recording is selected, its trial evaluation panel accepts an independent reference CSV with `start_ms,end_ms` target-present intervals. For the bundled mock above, choose `data/lw20_mock_truth.csv`: the saved report should show one matched interval, zero missed intervals, zero unmatched alert starts, and a 200 ms delay. Reports can be reopened and downloaded as JSON alongside their exact reference labels and hashes.

Reference times must share the recording's elapsed-millisecond clock. They may extend past its last event because an event log does not encode the recorder's stop time. This report matches new alert starts to supplied intervals; an alert already active when an interval begins is not counted as a new detection. Results depend on the labels and do not establish physical accuracy. See the [report contract](docs/REFERENCE.md#saved-dashboard-reports) for limits and interpretation.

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

Choose a fresh filename for each run; existing paths are refused. The log includes startup silence, recovery, alert transitions, and final Missing events when emitted by the monitor. This command runs independently of the dashboard. To save a multi-sensor simulation in session history, start it from the dashboard; the trial importer currently accepts only single-sensor LW20 recordings.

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

This is a local prototype with simulated monitoring and an unvalidated LW20/C serial trial runner. Object classification, position tracking, sensor fusion, and connected stations are not implemented. The protocol decoder and serial runner have not been verified with a physical sensor. Kilometer-scale scenario values are synthetic inputs and do not establish hardware detection range.

The HTTP service binds to loopback and has no user authentication or production deployment support. The monitor is single-threaded; callers serialize sensor updates and clock checks. Distance plots represent measurements, not object positions.

## Documentation

- [Architecture](docs/ARCHITECTURE.md): components, data flow, and system boundaries.
- [Reference](docs/REFERENCE.md): CLI, replay format, configuration, adapter contracts, event schema, and local API.
- [Roadmap](docs/ROADMAP.md): direction, planned work, and completion criteria.
