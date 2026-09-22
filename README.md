# Sentry system

A C++/Python learning project for a physical monitoring tower. The current milestone is a **local simulation platform**: a C++ monitoring core, a Python HTTP service, SQLite session history, and a browser dashboard. The core maintains independent sensor states, replays timestamped readings, detects sustained proximity, and records sensor health and alerts.

The long-term direction is multi-sensor tracking, camera integration, and connected stations. Simulated kilometer-scale distances are test inputs, not demonstrated hardware capability. There is no hardware integration or validated 50 km detection system here.

## Build and test

Run from the repository root. Requires a C++17 compiler, Make, and Python 3 for the local service and integration tests. The service uses Python's standard library, including SQLite; the dashboard uses plain HTML, CSS, and JavaScript. No third-party application dependencies or package installation are required.

```bash
make
make test
```

`make test` runs the C++ state-transition and deterministic simulated-adapter checks, ten end-to-end CLI tests, and seventeen HTTP/service integration tests. Adapter checks cover configuration, two independent sources sharing one session clock, and silence after their reading sequences finish. The CLI tests include registry loading, startup silence, recovery, independent settings, and validation before CSV creation. The service tests exercise C++ execution, SQLite migration/persistence, CSV export, request validation, registry snapshots, sessions with no events, recovery followed by sustained detection, and silent final ticks. Keep assertions enabled; the test build rejects `-DNDEBUG`. On a system using GCC, use `make CXX=g++`.

The GitHub Actions workflow **Sentry build and tests** runs `make test` from the repository root on pushes to `main` and pull requests targeting `main`. It uses Ubuntu 24.04 with the runner's Clang and Python, and keeps the Makefile's assertions enabled. After pushing, open the repository's **Actions** tab to see the hosted result. The workflow remains in `.github/workflows/cmake-single-platform.yml`, but now uses this project's Makefile rather than CMake/CTest.

Equivalent direct build:

```bash
mkdir -p build
clang++ -std=c++17 -Wall -Wextra -Wpedantic \
  cpp/main.cpp cpp/detector.cpp cpp/monitor.cpp cpp/replay.cpp \
  cpp/simulated_sensor.cpp cpp/tests.cpp \
  -o build/sentry
```

The VS Code default build task now calls `make`. All generated output belongs in `build/`; old `cpp/main` and `.dSYM` outputs are ignored and need not be deleted.

## Open the dashboard

```bash
make dashboard
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765) in a browser. Keep the terminal running; press **Ctrl+C** there to stop the service. `make dashboard` rebuilds the C++ engine when needed before starting Python.

Choose **Perimeter watch**, **Long-range simulation**, **Expected sensors**, or **Sensor recovery**, then select **Run scenario**. The service runs the C++ replay, saves its results, and starts browser playback of the recorded session. The dashboard provides:

- Play/pause, a timeline slider, and 0.25×, 0.5×, or 1× playback speed.
- Sensor cards and a known-sensor count that include registered sensors from their registration time. Cards show their individual boundary, missing timeout, alert duration, and sample gap, along with current alert/health state.
- An SVG distance-versus-time chart using each sensor's range and sample gap. A shared zone is shaded; different zones have separate dashed boundaries. Lines break at invalid readings or excessive gaps. It displays distance observations; there is no position map or object tracking yet.
- Event filters for a sensor, alert transitions, or sensor health. Selecting a sensor card or sensor filter also narrows the plot and its distance scale to that sensor.
- Saved sessions that can be reopened after restarting the service, plus **Export session CSV** for the complete session regardless of the current filters or playback position.

The browser marks a reading stale when the playback cursor is more than that sensor's `max_sample_gap_ms` past its last measurement. A previously healthy card then shows `STALE`, its zone becomes `UNKNOWN`, and its measurement is labeled not current. This display rule does not manufacture missing/recovery events or clear alerts: those transitions come from the C++ event history. Invalid and missing readings are also labeled not current.

**Expected sensors** loads the registry and ticks-only replay described below. At time 0, both sensors are `UNKNOWN` and awaiting their first reading; there are no measurements or events at that position. North becomes missing at 1 second and south at 1.5 seconds. Their distances stay empty, and the chart displays no fabricated points. A successful replay that ends before a timeout can be saved with zero events; a zero-duration session has playback controls disabled.

**Sensor recovery** continues that lesson with first readings at 1.6 seconds. Both sensors recover, but north's alert waits until 1.8 seconds, after nearby readings span the required 200 ms. An outside reading clears it at 1.9 seconds. Pause and drag the timeline to inspect these transitions; the walkthrough below gives the expected states.

History is stored in `build/sentry.sqlite3`. The session list shows the newest 100 runs; older runs remain in the database and can be opened through a saved `?run=...` URL. The creation date uses calendar time, while readings and playback use the simulated session clock. A final `TICK` contributes to playback duration even if it emits no event. Startup migrates older databases without deleting saved runs or events. Older sessions have no registered definitions and continue to use their saved global configuration.

For each run, the service copies the replay input, optional configuration/registry, and engine executable into a temporary directory before execution. Stored events, effective global and per-sensor settings, and SHA-256 hashes of the replay, executable, and optional registry describe those same snapshots. Sensor definitions are saved only after the C++ engine validates the inputs and completes the replay. The temporary copies are removed afterward; the database retains results and metadata, not a source/binary archive. Failed replays are not saved as completed sessions.

The HTTP server binds only to `127.0.0.1`, checks local Host headers, and rejects cross-origin writes. It is a local development service with no user authentication or production deployment support. Playback does not read live hardware.

To choose another port or history file after building:

```bash
make
python3 python/sentry_server.py --port 8766 --database build/alternate-history.sqlite3
```

## Local API

The dashboard uses the following endpoints on the same local server:

| Method and path | Result |
| --- | --- |
| `GET /api/health` | Engine-file availability and simulation mode |
| `GET /api/scenarios` | Available scenario IDs, descriptions, defaults, and expected sensor definitions |
| `POST /api/runs` | Execute a scenario and save a session; JSON body with `scenario_id` set to `proximity`, `long-range`, `registered`, or `recovery` |
| `GET /api/runs` | Newest 100 sessions with metadata |
| `GET /api/runs/{id}` | One saved session with ordered events |
| `GET /api/runs/{id}/events.csv` | Download the complete saved event history |

Run creation returns `201` on success and `409` if another replay is running. Scenario IDs are restricted to the supplied examples; the API does not accept arbitrary paths or commands. Non-finite measurements use JSON `null` for `distance_m` while `distance_raw` retains their original CSV text for export.

Session metadata includes `sensors`, a list of `{sensor_id, registered_at_ms, config}` definitions, and `registry_hash`, which is null when no registry was supplied. Unlisted sensor IDs use the session's global `config`. CSV export remains an event log; it does not add rows for definitions or invent observations for silent sensors.

## Run the scenarios

```bash
# Original lesson: one distance at a time, three nearby readings trigger an alert.
./build/sentry
./build/sentry < data/proximity_test.txt

# New mode: explicit timestamps, multiple sensors, and elapsed-duration detection.
make replay

# Synthetic kilometer-scale input and a configurable 6 km monitoring zone.
make long-range

# Expected sensors can go missing even when the replay has no measurements.
make registered-replay

# First readings restore health; nearby observation time starts at that reading.
make recovery-replay

# Poll north and south, then observe both becoming missing after their streams end.
make stream-demo

# Save structured event history. Choose a new output name for each run.
./build/sentry --replay data/timestamped_replay.txt --events build/events.csv

./build/sentry --help
```

The original mode still accepts 0.02–4.0 m, treats distances below 1.0 m as nearby, and starts an alert after three consecutive valid nearby readings. Its displayed timestamps are synthetic 100 ms steps. Any nonnumeric input ends that original loop.

## Timestamped replay format

Rows use `timestamp_ms sensor_id distance_m`. Blank lines and `#` comments are allowed. `TICK timestamp_ms` advances the simulated clock without inventing a sensor measurement.

```text
0 front 0.8
0 rear 2.0
100 front 0.7
200 front 0.6
TICK 1200
1300 front 2.0
```

This starts the front alert at 200 ms, reports that sensor missing at 1200 ms while preserving its alert, then reports recovery and clears the alert at 1300 ms. Rear maintains separate state.

Clock contract:

- Timestamps are nonnegative integer milliseconds since a common session origin, not Unix/calendar time.
- Replay records must be globally nondecreasing. A sensor's own reading timestamps must strictly increase. Different sensors may report at the same timestamp; ticks may share timestamps with readings.
- Duplicate or backward readings are rejected without changing detector state or refreshing sensor health. Backward ticks are also rejected.
- The clock advances only through records and ticks. EOF does not simulate additional silence. A future live adapter must call `advanceTime()` periodically using a monotonic clock aligned to the session origin.
- Sensor IDs contain 1–64 ASCII letters, digits, `_`, or `-`.

Malformed rows report line numbers to stderr, and later rows are still processed. Semantic reading rejections also produce `INPUT_REJECTED` events. Malformed rows that cannot be parsed are not represented as measurements. Exit status is `0` on success, `2` if replay records were rejected, and `1` for configuration, argument, or I/O failures.

## Configuration and detection rules

Pass `--config FILE` alongside `--replay FILE`. Configuration uses `key=value`, with optional comments. Unspecified keys retain defaults; unknown or repeated keys fail.

| Key | Default | Meaning |
| --- | ---: | --- |
| `min_distance_m` | 0.02 | Inclusive minimum accepted distance |
| `max_distance_m` | 4.0 | Inclusive maximum accepted distance |
| `zone_m` | 1.0 | A distance strictly below this boundary is inside |
| `required_duration_ms` | 200 | Minimum observed nearby duration before starting an alert |
| `max_sample_gap_ms` | 500 | Largest allowed gap between observations in a nearby streak |
| `missing_after_ms` | 1000 | Silence at or beyond this duration marks a sensor missing |

Range values must be finite, with `0 <= min < zone <= max`. Durations must be positive, and the missing timeout must exceed the maximum sample gap.

The duration detector starts a timer at the first valid inside reading. A later valid inside reading starts the alert once the duration threshold is met. Three rapid readings alone do not trigger it. A gap **greater than** `max_sample_gap_ms` breaks the pending streak; at exactly the configured maximum gap it remains eligible. This assumes continuity between suitably spaced observations; it is not proof of continuous physical presence.

NaN, infinity, and out-of-range distances reset the timer, mark the zone unknown, and preserve an active alert. A valid outside reading clears the alert. Silence likewise never clears an alert. Missing events are emitted once per missing episode, and a subsequent valid reading produces a recovery event. The timestamp of a missing event is when the clock check observed the timeout, which can be later than the timeout boundary.

There are three separate concepts:

- **Validity:** whether the current numeric measurement passes validation.
- **Health:** whether a known sensor is healthy, invalid, or missing.
- **Zone/alert:** what the latest usable observation implies, and whether an alert remains active.

After a gap exceeds `max_sample_gap_ms`, the zone becomes unknown even before the missing timeout. Replay inputs discover sensors on their first accepted timestamped measurement. Use a registry to start monitoring expected sensors before any readings arrive.

## Sensor registry for replay

Pass `--sensors FILE` together with `--replay FILE`:

```bash
./build/sentry --sensors data/registered_sensors.conf --replay data/silent_sensors_replay.txt
```

The supplied registry contains:

```ini
[north]

[south]
zone_m = 2.0
missing_after_ms = 1500
```

Each `[sensor_id]` section declares an expected sensor. Its optional `key=value` lines use the six configuration keys above. Each sensor independently inherits the settings supplied by `--config`, or the built-in defaults when no config file is given. Section overrides apply only to that sensor. Option order does not affect inheritance. Blank lines and `#` comments are allowed; an empty registry declares no expected sensors.

All declared sensors are registered at session time 0 before replay begins. The supplied replay has only `TICK` rows: `north` becomes missing at 1000 ms and `south` at 1500 ms, each with an unknown zone and no distance measurement or active alert. Later ticks do not repeat those missing events. A later valid reading from either sensor would produce recovery and a zone/detection event. EOF alone does not advance time.

Duplicate sections, invalid IDs, duplicate or unknown settings, settings outside a section, malformed headers, and invalid values stop the run with a registry line diagnostic and exit status 1. The complete registry is validated before an event log is created. Readings from IDs absent from the registry are still accepted and automatically discovered using the replay defaults; this is an expected-sensor list, not an allowlist.

The same command supports `--events NEW_CSV` for CSV output. The dashboard's **Expected sensors** scenario uses these files and saves the effective definitions with the run.

## Walk through recovery and detection

Run `make recovery-replay`, or choose **Sensor recovery** in the dashboard. This uses `data/registered_sensors.conf` and `data/registered_recovery_replay.txt` with the existing C++ monitor.

All timestamps are integer milliseconds from the same simulated session origin. Registration happens at 0; replay executes immediately without waiting for real time. `TICK 1000` advances the clock to 1000 ms without supplying a measurement. A row such as `1600 north 0.8` means north reports 0.8 meters at 1600 ms. Different sensors can report at the same timestamp.

| Session time | Expected result |
| --- | --- |
| 0–999 ms | Both sensors are Unknown; no readings or alerts |
| 1000 ms | North becomes Missing |
| 1500 ms | South becomes Missing too |
| 1600 ms | Both recover on their first valid readings; north is inside at 0.8 m and starts Checking, south is outside at 2.5 m |
| 1700 ms | North remains inside; observed nearby duration is 100 ms |
| 1800 ms | North remains inside; 200 ms of nearby observations starts its alert |
| 1900 ms | North reports 2.0 m, outside its 1 m boundary, and clears its alert |

There are nine recorded events, including separate recovery and detection events for each first reading. **Recovery means valid readings have resumed; it does not itself mean an alert should start.** Startup silence cannot establish that an object was nearby. North's nearby timer therefore starts at 1600 ms, with 100 ms sample gaps below its 500 ms maximum. South remains healthy and outside through the end of this session.

## Registering expected sensors in C++

Run the small registration example:

```bash
make registration-demo
```

It registers `north` at session time 0 ms with the default settings. Health is `UNKNOWN` through 999 ms, becomes `MISSING` at 1000 ms with no readings, and recovers when a valid outside reading arrives at 1100 ms. The events come from the same monitor used by replay; this example advances simulation time immediately.

For the streaming demo, run `make stream-demo`. It registers `north` and `south` at logical time 0 with the same default monitor settings. Both adapters use integer elapsed milliseconds from one shared `std::chrono::steady_clock` origin. About every 50 ms, the demo calls `advanceTime()` once, then polls both `SimulatedSensor` adapters and processes any returned readings with that same elapsed timestamp.

| Adapter | Distances in meters | First reading due | Interval after actual delivery |
| --- | --- | --- | --- |
| North | 0.8, 0.7, 0.6, 2.0 | 1200 ms | 150 ms |
| South | 2.5, 2.4, 2.3, 2.2, 2.1, 2.0, 2.2, 2.4 | 0 ms | 250 ms |

The adapters are configured in C++:

```cpp
SimulatedSensor north;
SimulatedSensor south(SimulatedSensorConfig{
    "south", {2.5, 2.4, 2.3, 2.2, 2.1, 2.0, 2.2, 2.4}, 0, 250});
```

`SimulatedSensorConfig` contains `sensorId`, `distancesMeters`, `firstReadingMs`, and `sampleIntervalMs`; its defaults produce the north sequence above. Each adapter owns a copy of its configuration and exposes its ID through `sensorId()`. The first-reading time is an offset from the **shared session start**, not the adapter's construction time. IDs must contain 1–64 ASCII letters, digits, underscores, or hyphens; the first-reading offset must be nonnegative and the interval positive. Invalid configuration throws `std::invalid_argument`. An empty sequence is allowed and is immediately finished. Raw distances, including out-of-range and non-finite values, are allowed for fault simulation; readings carry `Unknown` validity until the monitor validates them.

`poll(elapsedMs)` returns `std::optional<SensorReading>`, with `std::nullopt` while waiting or after the sequence ends. It never sleeps or reads its own clock. Poll times must be nonnegative and nondecreasing; invalid times throw `std::invalid_argument` without changing adapter state. A delayed poll returns at most one reading with its actual elapsed timestamp, without a catch-up burst. The next interval starts from that delivery time. Scheduling compares elapsed differences rather than adding deadlines, avoiding deadline overflow. The demo continues checking silence even when polling returns no reading.

When **both** adapters report `finished()`, normally around 1750 ms or later, the demo records that elapsed time and prints `Both simulated streams finished; observing silence for 1000 ms...`. It keeps advancing the monitor clock and polling about every 50 ms for another `monitorConfig.missingAfterMs` (1000 ms with the shared defaults). The final clock check happens before stopping. Adapter completion means no more readings are scheduled; it does not set sensor health or create a final reading. Each sensor becomes missing according to its own last actual reading time. The demo ends with `Observation complete; stream demo stopped.`, normally around 2750 ms or later.

Typically, north becomes missing at or after 1000 ms, recovers and starts checking at or after 1200 ms, starts an alert around 1500 ms, and clears it around 1650 ms. South supplies outside readings from the first poll and normally stays healthy without an alert while its sequence runs. During the observation period, north becomes missing around 2650 ms and south around 2750 ms. Both use the default 1 m zone, 200 ms required nearby duration, and 500 ms maximum sample gap; their zones become unknown once the gap exceeds 500 ms, before the 1000 ms missing timeout. Silence preserves any active alert, although both alerts are off in this example after the outside readings. Actual timestamps vary with operating-system scheduling; long gaps can reset the nearby streak and prevent north's alert sequence. This standalone simulation does not connect to hardware or provide a live dashboard feed.

The API call is:

```cpp
Monitor monitor;
monitor.registerSensor({"north", MonitorConfig{}});
```

`registerSensor(SensorDefinition)` copies the supplied sensor settings and records the current session clock as registration time. It leaves `lastReadingMs` empty until a reading arrives. Before that first reading, silence is measured from registration; afterward it is measured from the latest accepted reading timestamp. A first reading at registration time is allowed. A reading arriving at the missing deadline can produce `SENSOR_MISSING` followed by `SENSOR_RECOVERED` in the same call because the clock check runs before the measurement.

Each registered sensor uses its own distance limits, zone, required duration, allowed sample gap, and missing timeout. Invalid IDs, invalid settings, or an already known ID throw `std::invalid_argument` without replacing existing state. Registration does not advance time or emit a measurement event. As with replay, `advanceTime()` or a new reading must advance the clock for timeouts to be checked.

Unregistered IDs remain automatically discoverable using the `Monitor` constructor's configuration, preserving existing replay behavior. Explicit C++ definitions use the settings supplied in `SensorDefinition`; `MonitorConfig{}` supplies the standard defaults, even when the monitor was constructed with different defaults. The registry loader described above applies replay defaults before passing each definition to this API.

## Event history

`--events NEW_CSV` writes one row per event, including routine observations. Existing files are refused to avoid overwriting an earlier run. Store generated logs under `build/`.

Columns: `timestamp_ms`, `sensor_id`, `event`, `distance_m`, `validity`, `health`, `zone`, `alert_active`, `near_duration_ms`, `message`.

Events include `CHECKING`, `ALERT_STARTED`, `INSIDE`, `OUTSIDE`, `ALERT_CLEARED`, `SENSOR_ERROR`, `SENSOR_MISSING`, `SENSOR_RECOVERED`, and `INPUT_REJECTED`. Timeout rows have no distance; rejected readings retain their supplied timestamps for diagnosis. Non-finite distances are written as textual `nan`/`inf` values with `NON_FINITE` validity. Recovery and its resulting zone/alert transition may appear as two events at the same time.

## Code map

| File | Responsibility |
| --- | --- |
| `cpp/sensor_reading.h` | Shared measurement and validity types |
| `cpp/simulated_sensor.h/.cpp` | Configurable simulated sensor adapter with caller-supplied elapsed time |
| `cpp/detector.h/.cpp` | Distance validation and original count-based detector |
| `cpp/monitor.h/.cpp` | Configurable duration detector, sensor state, structured events |
| `cpp/replay.h/.cpp` | Replay/config/registry parsing and event formatting |
| `cpp/main.cpp` | CLI, input/output, selecting the scenario |
| `cpp/tests.cpp` | C++ validation and state-transition checks |
| `cpp/registration_demo.cpp` | Expected-sensor silence and first-reading recovery example |
| `cpp/stream_demo.cpp` | Shared monotonic clock, periodic silence checks, and two simulated adapters |
| `python/sentry_server.py` | Loopback HTTP API, C++ replay execution, input snapshots, SQLite history |
| `web/index.html` | Dashboard layout and controls |
| `web/app.js` | Session loading, playback, freshness display, distance chart, and event filters |
| `web/style.css`, `web/favicon.svg` | Dashboard presentation and icon |
| `tests/test_cli.py` | CLI, replay, history, recovery, and configuration integration checks |
| `tests/test_server.py` | HTTP → C++ → SQLite integration, export, request validation, and snapshot checks |
| `data/` | Repeatable example scenarios and simulation configuration |
| `docs/PROGRESS.md` | Milestones, verification history, and next lesson |

## Limits and next steps

The C++ monitor is single-threaded and supports individual settings for registered sensors through its API and the replay registry. The dashboard uses saved sensor definitions and still discovers additional sensors from recorded readings. The local service permits one replay at a time and offers only the supplied scenarios; it has no registry editor or upload endpoint. A distance reading is not an object track; multiple objects, direction/position, and matching observations across sensors are not implemented. The state map grows with known sensor IDs. SQLite provides persistent history on this computer; distributed logging, station networking, user accounts, and retention/backup management are not implemented.

Next: save the actual streaming demo's event history to a CSV file from the command line, before adding a live dashboard feed. Streaming CSV output is not implemented yet. Movement estimation, timestamped camera observations, sensor fusion, and connected stations remain separate milestones. Hardware range, terrain coverage, false-alarm rates, and reliability must eventually be established by field measurements.
