# Reference

Commands run from the repository root on macOS or Linux. Build requirements are a C++17 compiler, Make, and Python 3 with SQLite support. The streaming executable uses POSIX file APIs for exclusive log creation. Generated binaries, logs, and the default session database belong in `build/`.

## Build and verification

```bash
make
make test
```

`make test` runs C++ validation, state-transition, and deterministic adapter checks, followed by Python CLI tests for replay and streaming (`tests/test_cli.py` and `tests/test_stream_cli.py`), HTTP/service integration tests (`tests/test_server.py` and `tests/test_stream_server.py`), and trial-report checks (`tests/test_trial_report.py`). Service checks cover incremental persistence, early stop, failure retention, concurrency, database ownership, restart recovery, and replay compatibility. Assertions must remain enabled; the C++ test build rejects `-DNDEBUG`. The default compiler is Clang; use `make CXX=g++ test` for GCC.

The [Sentry build and tests workflow](../.github/workflows/ci.yml) runs `make test` on Ubuntu 24.04 for pushes to `main` and pull requests targeting `main`. Hosted results are available in the repository's Actions tab.

Equivalent direct build:

```bash
mkdir -p build
clang++ -std=c++17 -Wall -Wextra -Wpedantic \
  cpp/main.cpp cpp/detector.cpp cpp/monitor.cpp cpp/replay.cpp \
  cpp/simulated_sensor.cpp cpp/lw20_ascii.cpp cpp/lw20_mock.cpp \
  cpp/tests.cpp -o build/sentry
```

## Command line

```text
sentry
sentry --help
sentry --test
sentry --replay FILE [--config FILE] [--sensors FILE] [--events NEW_CSV]
sentry --lw20-frames FILE [--config FILE] [--events NEW_CSV]
```

The executable is `./build/sentry`. `--config` and `--events` work with either `--replay` or `--lw20-frames`; `--sensors` is replay-only. `--test` runs the C++ checks; `make test` additionally runs the Python integration tests.

| Command | Behavior |
| --- | --- |
| `./build/sentry < data/proximity_test.txt` | Count-based distance input on standard input |
| `make replay` | Timestamped multi-sensor scenario |
| `make long-range` | Synthetic kilometer-scale inputs and a configurable 6 km zone |
| `make registration-demo` | C++ registration, startup silence, and recovery example |
| `make registered-replay` | Registered sensors with ticks and no measurements |
| `make recovery-replay` | Registered sensors recovering and resuming detection |
| `make stream-demo` | Two simulated sources on a shared elapsed clock, followed by silence observation |
| `make lw20-mock` | Virtual LW20/C ASCII reply fragments, parser faults, and monitor transitions |
| `make lw20-report` | Ground-truth comparison for the bundled virtual LW20/C run |
| `make build/lw20_live` | Build the standalone POSIX LW20/C serial trial runner |
| `make dashboard` | Build both executables and start the local HTTP service |

With no arguments, the CLI accepts distance values from standard input. This count-based mode accepts 0.02–4.0 m, treats values below 1.0 m as nearby, and starts an alert after three consecutive valid nearby readings. Displayed timestamps advance by synthetic 100 ms steps. Nonnumeric input, including `q`, ends the loop.

### Streaming executable

```text
stream_demo
stream_demo --help
stream_demo --describe
stream_demo --events NEW_CSV
stream_demo --profile FILE [--events NEW_CSV]
stream_demo --describe --profile FILE
```

Build it with `make build/stream_demo`, then run `./build/stream_demo`. `make stream-demo` builds and runs the same simulation without a file output option.

```bash
make build/stream_demo
./build/stream_demo --events build/stream-events.csv
```

`--events` requires a new output path whose parent directory already exists. The file is created exclusively before the simulation starts; an existing path, including a symbolic link, is refused without changing its contents. Choose a new filename for another run. `--help` appears alone. `--describe` may be combined with `--profile`, but not `--events`.

`--describe` prints JSON without starting a simulation or creating a log. It identifies the selected profile, `timestamp_unit: "ms"`, effective monitor `config`, registered `sensors`, and `sources` with IDs, first-reading offsets, sample intervals, and distance sequences. Description and execution use the same validated profile. The service reads this descriptor from its executable and profile snapshots to record the settings actually used.

### Streaming profile format

The built-in `two-sensor` profile remains the default. A file can supply a different finite simulation:

```ini
[profile]
id=fault-recovery
[monitor]
zone_m=1
missing_after_ms=1000
[sensor east]
first_reading_ms=1200
sample_interval_ms=250
distances_m=0.8,9,0.7,0.6,2
```

`[monitor]` accepts the same six keys as [configuration and detection rules](#configuration-and-detection-rules); omitted keys use the defaults. Each `[sensor ID]` needs `first_reading_ms`, `sample_interval_ms`, and `distances_m`. Sensor and profile IDs use 1–64 letters, digits, `_`, or `-`. All timestamps and intervals are nonnegative integer milliseconds from one steady-clock session origin; distances are finite meters. An empty `distances_m=` registers a sensor that never sends a reading. Out-of-range finite values, such as 9 m with a 4 m maximum, exercise the monitor's invalid-reading path.

The loader rejects duplicate sections/keys, unknown settings, malformed values, and profiles exceeding the finite bounds before creating an event file. A profile is at most 64 KiB, has 1–8 sensors with at most 32 readings each, limits first readings to 10 seconds and intervals to 50–2000 ms, and requires the last scheduled reading plus the missing timeout to fit within 12 seconds. `missing_after_ms` is at most 4000. The service offers only its listed, repository-owned profiles; a caller cannot submit an arbitrary file path.

With logging enabled, the terminal still receives its normal output. The CSV contains the header and monitor events in emission order, using the shared [event schema](#event-csv). Events from both clock checks and readings are included with their actual session timestamps. Startup, completion, and observation-progress messages are terminal output only.

Exit status is `0` after a successful run, `--help`, or `--describe`, and `1` for invalid arguments or runtime/output failures. `SIGTERM` and `SIGINT` request a graceful stop: the loop stops, the log closes, and the executable returns `143` or `130`, respectively. Stopping does not invent measurements or health/alert transitions. A failure after creation may leave a partial CSV; preserve it for diagnosis and select a new path for a retry. A successful close does not guarantee durability across power loss.

### LW20/C ASCII reply mock

`make lw20-mock` executes `./build/sentry --lw20-frames data/lw20_mock_frames.txt`. The fixture is a virtual byte transport based on LightWare's documented `?LDF` reply `ldf,0:<meters>\r\n`; it is **not** a serial-device recording. See the [manufacturer's LW20/C product guide, revision 13.4](https://lightwarelidar.com/wp-content/uploads/2025/12/LW20-Product-Guide-V13.4_Corrected.pdf), ASCII command list and troubleshooting sections. This mode does not open a serial port or send a query.

Each noncomment row is `timestamp_ms HEX_BYTES`, `TICK timestamp_ms`, or `DISCONNECT timestamp_ms`. Hex bytes can split a reply across rows; a disconnect discards an unfinished reply. All timestamps are nonnegative, nondecreasing integer milliseconds from the same **virtual** session origin. `TICK` advances silence without bytes. A complete, well-formed reply supplies one distance at its receipt timestamp. A chunk containing multiple complete replies supplies only its latest value. Broken, oversized, unrelated, or unfinished replies supply no measurement; they do not refresh health. The decoder maps the guide's `230` and `-1` lost-signal markers to an invalid `-1` meter reading before the monitor validates it. The mock registers `lw20` at time 0 and emits normal monitor events to the terminal and, optionally, to `--events NEW_CSV`. Input schedule syntax, time order, and bounds are validated before event-log creation; the fixture is limited to 64 KiB, 4096 rows, 256 bytes per row, and one virtual hour. The default monitor settings apply unless `--config FILE` is supplied. EOF does not advance the clock beyond the last row.

The bundled fixture exercises missing input at 1000 ms, recovery at 1200 ms, alert start at 1400 ms, alert clearance at 1700 ms, a lost-signal error at 1900 ms, and another missing transition at 3000 ms. Two broken/incomplete replies are reported separately from engine events. A virtual one-minute 20 Hz continuity check with a dropout is part of the C++ test runner; it executes immediately and does not measure wall-clock latency.

The dashboard's **LW20/C protocol mock** recorded scenario snapshots the same fixture and C++ executable, stores the fixture hash, registers `lw20` from session time 0, and saves the resulting events for playback/export. It executes virtual time immediately; it is not a live sensor session.

### LW20/C serial trial runner

For a physical trial, the recommended entry point is `python3 python/lw20_capture.py --port DEVICE --trial-id UNIQUE_ID [--notes TEXT]`. It launches the C++ runner with a 60-second default duration and creates a new directory under `build/trials/`. The directory contains `monitor.conf`, `events.csv`, `truth.csv`, and `manifest.json`. The manifest records the trial ID, declared notes, serial path, requested duration, UTC start/finish times, process result, and SHA-256 hashes of the runner and capture files. A completed manifest documents file identity; it does not authenticate the operator notes or prove physical performance. Bundle names are restricted to 1–64 letters, numbers, dots, underscores, and hyphens, and an existing bundle is never replaced. Use `--config`, `--duration-ms`, or `--output-dir` to change the defaults.

Build with `make build/lw20_live`, then run `./build/lw20_live --port DEVICE [--config FILE] [--duration-ms N] [--events NEW_CSV] [--truth NEW_CSV]`. The default duration is 30,000 ms; `N` must be 1–3,600,000 ms. `data/lw20_live.conf` is an example trial configuration with numeric acceptance through 100 m and a 5 m software zone. Identify the actual macOS `/dev/cu.*` or Linux `/dev/tty*` device path and choose new CSV paths under `build/`. The program does not configure sensor settings beyond querying distance, and it does not calibrate the sensor.

The runner opens a POSIX TTY at the manufacturer's default 115200 baud, 8 data bits, no parity, 1 stop bit, and no flow control. It sends `?LDF\r\n` every 100 ms. LightWare documents that the first command after power-up selects UART mode and receives no response, so the runner continues querying and relies on the monitor's startup-silence timeout. Each complete `ldf,0:<meters>\r\n` reply is stamped when received using elapsed integer milliseconds from one `steady_clock` origin. A 20 ms poll periodically advances the monitor even when no bytes arrive. Transport loss closes the port, discards any partial reply, and retries the same path every 250 ms. Reopening does not create a measurement or reset the monitor's clock. The serial path must be a TTY; a renamed device path must be supplied in a new run. A read chunk with multiple replies retains only the latest at that chunk's receipt time.

`--events` creates a new replay-schema CSV. `--truth` independently creates a `start_ms,end_ms` reference CSV and enables line-based controls on standard input: `s`/`start` opens a target-present interval, `e`/`end` closes and saves it, `q`/`quit` finishes normally, and `h`/`help` prints the controls. Press Enter after each command. Both files use the exact monotonic clock owned by this process. Labels must come from an observation independent of sensor alerts. Duplicate starts, unmatched ends, and unknown commands are reported and ignored. A still-open interval is discarded at shutdown. Standard-input EOF disables labeling without stopping sensing.

Event and truth paths must differ. Both destinations are checked before either is created; final creation is exclusive and refuses existing files and symlinks. Invalid arguments, configuration, or initial port access fail before file creation. A later creation, write, or close failure returns 1 and may leave a partial new file. During a run, malformed replies do not refresh health; the manufacturer's `-1` and `230` lost-signal values become invalid measurements. `SIGINT`/`SIGTERM` close the logs and return 130/143; `q` and normal duration completion return 0. A successful close is not a durability guarantee. This command has been exercised with pseudo-terminals, not with an actual LW20/C, USB adapter, or outdoor target. Import its event CSV and matching complete configuration through the dashboard, then evaluate the recording with its truth CSV.

### Trial CSV import

The Import a recorded session form uploads saved events and their declared settings. Supply a title (1–80 characters), select Simulated input or Physical device trial (user declared), choose the event CSV and the complete monitor `.conf` used to record it, and optionally add notes (up to 2000 characters). All six configuration keys must appear exactly once; the importer does not guess omitted defaults. `data/lw20_mock.conf` supplies the mock's full defaults, and `data/lw20_live.conf` supplies the example physical-trial settings. Use the same file when recording and importing.

Imports currently accept the single sensor ID `lw20`, the exact event columns below, and ordered nonnegative session timestamps through 86,400,000 ms (24 hours). Equal timestamps are allowed for recovery/measurement event pairs. Limits are 8 MiB of UTF-8 CSV, 40,000 event rows, 4096 bytes of configuration, and 256 characters per event message. The final CSV record must end in a newline; LF and CRLF are supported. Header-only files create an empty session with unknown sensor state and duration zero. Malformed CSV, incomplete rows, unknown fields, invalid enums/booleans/numbers, inconsistent event fields, and invalid monitor settings are rejected before any history is written. Finite valid measurements must agree with the supplied range and zone; legitimate non-finite fault records retain their raw value for export. This checks schema and per-row consistency, not proof of the event sequence or original hardware behavior.

Successful imports save ordered events, effective settings, original configuration text, notes, and CSV/configuration SHA-256 hashes together in one database transaction. They reopen through the existing playback, charts, filters, and CSV export. The label **Physical trial · user declared** records the importer's statement; the service cannot independently establish the source or actual recording settings. `created_at` is the import time, and `duration_ms` is the last saved event timestamp, not necessarily the full trial duration. `engine_hash` is empty because the original executable is unknown. Exports preserve parsed field values but may normalize CSV quoting and line endings, so their byte hash can differ from the upload hash.

Large sessions retain every imported event. At each playback position, the dashboard renders the latest 1,000 matching chart events and latest 500 matching table rows, with notices when those limits apply. Move playback earlier to review older observations; CSV export includes the entire session.

### Trial report

`make lw20-report` runs the LW20 protocol mock fixture in a temporary directory and compares its event CSV with `data/lw20_mock_truth.csv`, which labels one target interval `[1200,1700)` ms. It reports one matched interval and a 200 ms alert delay. For another saved event CSV and an independently labeled truth file, use:

```bash
python3 python/trial_report.py --events build/NEW.csv --truth data/lw20_mock_truth.csv --sensor lw20
```

The truth file has `start_ms,end_ms` columns with positive, ordered, nonoverlapping intervals. Both files must use the same session origin. The report matches at most one `ALERT_STARTED` per interval, counts missed intervals and unmatched starts, and counts sensor health transitions. It does not infer target identity or prove physical detection; a real trial requires independently measured and timed truth data.

### Saved dashboard reports

Select an imported LW20 recording and supply its independent reference CSV in the trial evaluation panel. Reference times are elapsed integer milliseconds on the same clock as the recording, using start-inclusive, end-exclusive intervals `[start_ms,end_ms)`. Do not derive reference labels from the monitor alerts being evaluated. The bundled mock's `data/lw20_mock_truth.csv` gives one matched interval and a 200 ms delay when used with the corresponding imported mock recording.

The dashboard accepts complete UTF-8 LF/CRLF CSV files with exactly `start_ms,end_ms` columns, up to 64 KiB and 1,000 ordered, nonoverlapping intervals. Each interval must have positive duration and remain within 24 hours of the recording's session origin. A label may end after the last saved event: the event CSV ends at the last emitted monitor event, which is not necessarily when recording stopped. Such a label remains a user-supplied statement; the event file alone cannot prove the trial end. A header-only file declares no target-present intervals; it is valid and leaves all alert starts unmatched. Empty event recordings cannot be evaluated. Service-generated replay/stream sessions must first be exported and imported as supported LW20 recordings to use this interface.

The `alert-start-interval-v1` algorithm uses the existing CLI evaluator: the first unused alert start within each interval is matched, and delay is that start minus the interval start. An already-active alert is not a new detection. Extra starts within an interval remain unmatched. `first_alert_delay_ms` contains matched delays in reference-interval order and omits intervals without a match. Unmatched starts are not automatically proven false alarms; absent or inaccurate labels can also explain them. Health values count transition events, not downtime. No accuracy percentage or physical performance certification is inferred.

Each successful evaluation creates a new immutable report, with a maximum of 20 per recording. Previous reports, labels and the underlying event history remain unchanged. Reports retain the exact reference text/hash, parsed intervals, algorithm version, creation time, results, recording ID, declared source and recording/configuration hashes. The dashboard reopens report history and downloads the selected report as JSON. Hashes identify submitted content and do not establish independent ground truth. A failed validation or report write leaves both earlier reports and the recording intact.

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
- The clock advances only through records and ticks. EOF does not simulate additional silence. A streaming caller must call `advanceTime()` periodically using a monotonic clock aligned to the session origin.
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
- **Health:** whether a sensor is unknown, healthy, invalid, or missing.
- **Zone/alert:** what the latest usable observation implies, and whether an alert remains active.

After a gap exceeds `max_sample_gap_ms`, the zone becomes unknown even before the missing timeout. Replay inputs discover sensors on their first accepted timestamped measurement. Use a registry to start monitoring expected sensors before any readings arrive.

## Sensor registry for replay

Pass `--sensors FILE` together with `--replay FILE`:

```bash
./build/sentry --sensors data/registered_sensors.conf --replay data/silent_sensors_replay.txt
```

Example registry:

```ini
[north]

[south]
zone_m = 2.0
missing_after_ms = 1500
```

Each `[sensor_id]` section declares an expected sensor. Its optional `key=value` lines use the six configuration keys above. Each sensor independently inherits the settings supplied by `--config`, or the built-in defaults when no config file is given. Section overrides apply only to that sensor. Option order does not affect inheritance. Blank lines and `#` comments are allowed; an empty registry declares no expected sensors.

All declared sensors are registered at session time 0 before replay begins. The supplied replay has only `TICK` rows: `north` becomes missing at 1000 ms and `south` at 1500 ms, each with an unknown zone and no distance measurement or active alert. Later ticks do not repeat those missing events. A later valid reading from either sensor would produce recovery and a zone/detection event. EOF alone does not advance time.

Duplicate sections, invalid IDs, duplicate or unknown settings, settings outside a section, malformed headers, and invalid values stop the run with a registry line diagnostic and exit status 1. The complete registry is validated before an event log is created. Readings from IDs absent from the registry are still accepted and automatically discovered using the replay defaults; this is an expected-sensor list, not an allowlist.

The same command supports `--events NEW_CSV` for CSV output. The dashboard's **Expected sensors** scenario uses the supplied registry and replay and saves the effective definitions with the run.

### Recovery scenario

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

## C++ registration and simulated streaming

Run the registration example:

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

Typically, north becomes missing at or after 1000 ms, recovers and starts checking at or after 1200 ms, starts an alert around 1500 ms, and clears it around 1650 ms. South supplies outside readings from the first poll and normally stays healthy without an alert while its sequence runs. During the observation period, north becomes missing around 2650 ms and south around 2750 ms. Both use the default 1 m zone, 200 ms required nearby duration, and 500 ms maximum sample gap; their zones become unknown once the gap exceeds 500 ms, before the 1000 ms missing timeout. Silence preserves any active alert, although both alerts are off in this example after the outside readings. Actual timestamps vary with operating-system scheduling; long gaps can reset the nearby streak and prevent north's alert sequence. The command-line run is independent of the service. The dashboard starts its own instance of the same simulation; neither path connects to physical hardware.

Register a sensor through the C++ API:

```cpp
Monitor monitor;
monitor.registerSensor({"north", MonitorConfig{}});
```

`registerSensor(SensorDefinition)` copies the supplied sensor settings and records the current session clock as registration time. It leaves `lastReadingMs` empty until a reading arrives. Before that first reading, silence is measured from registration; afterward it is measured from the latest accepted reading timestamp. A first reading at registration time is allowed. A reading arriving at the missing deadline can produce `SENSOR_MISSING` followed by `SENSOR_RECOVERED` in the same call because the clock check runs before the measurement.

Each registered sensor uses its own distance limits, zone, required duration, allowed sample gap, and missing timeout. Invalid IDs, invalid settings, or an already known ID throw `std::invalid_argument` without replacing existing state. Registration does not advance time or emit a measurement event. As with replay, `advanceTime()` or a new reading must advance the clock for timeouts to be checked.

The monitor is single-threaded. Callers must serialize registration, `process()`, and `advanceTime()` calls.

Unregistered IDs remain automatically discoverable using the `Monitor` constructor's configuration, preserving existing replay behavior. Explicit C++ definitions use the settings supplied in `SensorDefinition`; `MonitorConfig{}` supplies the standard defaults, even when the monitor was constructed with different defaults. The registry loader applies replay defaults before passing each definition to this API.

## Event CSV

Replay, simulated streaming, and LW20/C serial trial event logs write a header and one row per event, including routine observations. They share the C++ `writeEventHeader()` and `writeEventCsv()` serializers. Existing files are refused to avoid overwriting an earlier run. Store generated logs under `build/`.

Columns: `timestamp_ms`, `sensor_id`, `event`, `distance_m`, `validity`, `health`, `zone`, `alert_active`, `near_duration_ms`, `message`.

Events include `CHECKING`, `ALERT_STARTED`, `INSIDE`, `OUTSIDE`, `ALERT_CLEARED`, `SENSOR_ERROR`, `SENSOR_MISSING`, `SENSOR_RECOVERED`, and `INPUT_REJECTED`. Timeout rows have no distance; rejected readings retain their supplied timestamps for diagnosis. Non-finite distances are written as textual `nan`/`inf` values with `NON_FINITE` validity. Recovery and its resulting zone/alert transition may appear as two events at the same time.

The service incrementally reads this schema from the streaming child it owns. Standalone LW20 CSV import is supported through Import trial with an accompanying complete configuration and declared source. Other standalone sensor logs are not yet supported. A CSV by itself contains events, not the full session configuration and provenance metadata stored for service-managed sessions.

## Dashboard and local history

```bash
make dashboard
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765) in a browser. Keep the terminal running; press **Ctrl+C** there to stop the service. `make dashboard` rebuilds both C++ executables when needed before starting Python.

Choose a simulation profile, then select **Start live simulation**. The built-in north/south example and the file-backed **Fault and recovery** example register sensors at time 0. The display follows persisted engine events. **Stop simulation** requests an early stop and preserves saved events. The session status becomes `completed`, `stopped`, or `failed`; the history remains available for playback and CSV export. Starting another stream or replay is disabled while a stream runs.

While running, the browser polls about every 200 ms and labels the display **State at latest saved event**. Its clock follows the latest persisted event timestamp, not elapsed browser time. Playback controls and browser CSV export become available after the stream ends. Reloading the page discovers an active stream; losing the browser connection does not stop the simulation. Failed updates leave the last saved state visible and retry automatically.

Choose **Perimeter watch**, **Long-range simulation**, **Expected sensors**, or **Sensor recovery**, then select **Run scenario**. The service runs the C++ replay, saves its results, and starts browser playback of the recorded session. The dashboard provides:

- Play/pause, a timeline slider, and 0.25×, 0.5×, or 1× playback speed.
- Sensor cards and a known-sensor count that include registered sensors from their registration time. Cards show their individual boundary, missing timeout, alert duration, and sample gap, along with current alert/health state.
- An SVG distance-versus-time chart using each sensor's range and sample gap. A shared zone is shaded; different zones have separate dashed boundaries. Lines break at invalid readings or excessive gaps. It displays distance observations; there is no position map or object tracking yet.
- Event filters for a sensor, alert transitions, or sensor health. Selecting a sensor card or sensor filter also narrows the plot and its distance scale to that sensor.
- Saved sessions that can be reopened after restarting the service, plus **Export session CSV** for the complete session regardless of the current filters or playback position.

The browser marks a reading stale when the playback cursor is more than that sensor's `max_sample_gap_ms` past its last measurement. A previously healthy card then shows `STALE`, its zone becomes `UNKNOWN`, and its measurement is labeled not current. This display rule does not manufacture missing/recovery events or clear alerts: those transitions come from the C++ event history. Invalid and missing readings are also labeled not current.

**Expected sensors** loads the registry and ticks-only replay described above. At time 0, both sensors are `UNKNOWN` and awaiting their first reading; there are no measurements or events at that position. North becomes missing at 1 second and south at 1.5 seconds. Their distances stay empty, and the chart displays no fabricated points. A successful replay that ends before a timeout can be saved with zero events; a zero-duration session has playback controls disabled.

**Sensor recovery** supplies first readings at 1.6 seconds after both sensors have become Missing. Both sensors recover, but north's alert waits until 1.8 seconds, after nearby readings span the required 200 ms. An outside reading clears it at 1.9 seconds. The recovery scenario table above lists the expected transitions.

History is stored in `build/sentry.sqlite3`. The session list shows the newest 100 runs; older runs remain in the database and can be opened through a saved `?run=...` URL. Creation and stream termination dates use calendar time, while readings and playback use the engine's session clock. For replay, a final `TICK` contributes to playback duration even if it emits no event. For streams, `duration_ms` is the latest saved event timestamp and is zero before the first event. Startup migrates older databases without deleting saved runs or events. Older sessions without registered definitions continue to use their saved global configuration.

For each replay, the service copies the input, optional configuration/registry, and executable into a temporary directory before execution. Stored events, effective global and per-sensor settings, and SHA-256 hashes of the replay, executable, and optional registry describe those same snapshots. Sensor definitions are saved only after the C++ engine validates the inputs and completes the replay. Failed replays are not saved as completed sessions.

For a stream, the service snapshots the executable and validates its `--describe` output before creating a `running` session. It saves effective settings, registered sensors, source schedules, the executable hash, and a SHA-256 hash of the exact descriptor output bytes. Complete validated CSV records are appended in order; each append commits its event and updated counts together. Failed or stopped streams retain the valid prefix already committed. Temporary copies are removed after execution; the database retains results and metadata, not a source/binary archive.

Only one server may own a database, enforced with an advisory lock at `<resolved database path>.stream.lock`. The lock file may remain after shutdown; ownership is the operating-system lock, not the file's existence. Normal shutdown stops and reaps the active child. After an abrupt interruption, the next owning server marks unfinished streams `failed` with an interruption reason and preserves their committed events. It does not resume them. The current worker enforces a 15-second runtime limit and checks 1 MiB limits for event and diagnostic output files.

The HTTP server binds only to `127.0.0.1`, checks local Host headers, and rejects cross-origin writes. It is a local development service with no user authentication or production deployment support. Playback does not read live hardware.

To choose another port or history file after building:

```bash
make build/sentry build/stream_demo
python3 python/sentry_server.py --port 8766 --database build/alternate-history.sqlite3
```

## Local API

The dashboard uses the following endpoints on the same local server:

| Method and path | Result |
| --- | --- |
| `GET /api/health` | Replay-engine `status` (`ready` or `engine_missing`), boolean `stream_engine_available`, and `mode: "simulation"` |
| `GET /api/scenarios` | Available scenario IDs, descriptions, defaults, and expected sensor definitions |
| `POST /api/runs` | Execute a scenario and save a session; JSON body with `scenario_id` set to `proximity`, `long-range`, `registered`, `recovery`, or `lw20-mock` |
| `POST /api/trials` | Validate and save one LW20 trial upload; return `201` with the saved session and ordered events |
| `GET /api/trials/{id}/reports` | List immutable evaluations for an imported recording, newest first, as `{ "reports": [...] }` |
| `POST /api/trials/{id}/reports` | Validate `{ "truth_csv": "..." }`, evaluate the imported recording and save a report; return `201` |
| `GET /api/stream-profiles` | Available streaming profile IDs, titles, and descriptions |
| `POST /api/streams` | Start a simulation; JSON body `{}` for the default or `{"profile_id":"fault-recovery"}`; return `202` with the initial session |
| `GET /api/streams/active` | `{ "run": <session or null> }` for the stream currently owned by this server |
| `POST /api/streams/{id}/stop` | Request stop; JSON body `{}`; return `202` with the current session snapshot |
| `GET /api/runs` | Newest 100 sessions with metadata |
| `GET /api/runs/{id}` | One saved session with ordered events |
| `GET /api/runs/{id}/events.csv` | Download all committed events; for a running stream this is the current saved prefix |

Replay creation returns `201` on success. Replay and stream creation return `409` while either execution type holds the shared run lock. Stream start and stop are asynchronous; poll the session endpoint until `status` is terminal. Repeating stop for a terminal stream returns its unchanged result. An unknown stream ID returns `404`; attempting to stop a replay returns `409`. Stream POST requests accept `{}` or one known `profile_id`; other fields and IDs return `400`, and a non-JSON content type returns `415`. Startup errors return `500`; failures after a stream is created are recorded on that session.

Trial import accepts a JSON object with exactly `title`, `source_type`, `notes`, `config_text`, and `events_csv`. All values are strings; `source_type` is `simulation` or `physical_trial`, and notes may be empty. The HTTP JSON body limit is 12 MiB for this endpoint; existing execution endpoints retain their 4096-byte limit. Invalid uploads return `400`, unsupported content types return `415`, and the shared run lock returns `409` while another session is active. Imports do not execute commands or accept filesystem paths. Source/config labels are user supplied, so importing does not substitute the installed engine's hash. Saved runs have `kind: "trial_import"`, `status: "completed"` (import finished), and `trial: {source_type, notes, config_text, config_hash}`. The existing list, detail and export endpoints serve imports alongside previous sessions.

Scenario IDs are restricted to the supplied examples; the API does not accept arbitrary paths, commands, or stream configuration. Non-finite measurements use JSON `null` for `distance_m` while `distance_raw` retains their original CSV text for export.

Report POST requests accept exactly one string field, `truth_csv`, with a 128 KiB JSON body limit. Duplicate/unknown fields or invalid labels return `400`; an unknown recording returns `404`; unsupported session kinds, empty recordings, 20 existing reports, or an active execution holding the shared lock return `409`. Content-type and origin/host checks match other creation endpoints. Report persistence failures return `500` without modifying saved recording data. Reports contain `id`, `run_id`, `created_at`, `sensor_id`, `algorithm`, `truth_csv`, `truth_hash`, parsed `intervals`, `result`, and `recording: {source_type, source_hash, config_hash, last_event_ms}`. GET supports imported recordings even if they have no reports yet.

Session metadata includes `sensors`, a list of `{sensor_id, registered_at_ms, config}` definitions, and `registry_hash`, which is null when no registry was supplied. Unlisted sensor IDs use the session's global `config`. CSV export remains an event log; it does not add rows for definitions or invent observations for silent sensors.

Streaming sessions add the following fields. Existing replay sessions retain their metadata shape and have no streaming lifecycle fields.

| Field | Meaning |
| --- | --- |
| `kind` | `"stream"` |
| `status` | `"running"`, `"completed"`, `"stopped"`, or `"failed"` |
| `error` | Failure reason, or `null` |
| `ended_at` | UTC calendar timestamp when finalized or recovered, or `null` while running |
| `profile` | Selected profile ID, currently `"two-sensor"` or `"fault-recovery"` |
| `sources` | Source definitions with `sensor_id`, `first_reading_ms`, `sample_interval_ms`, and `distances_m` |

Stream `source_hash` hashes the descriptor output; replay `source_hash` hashes the input replay file. In both cases `engine_hash` identifies the executable snapshot used. Events have contiguous zero-based `seq` values and stream timestamps are nondecreasing; multiple transitions at the same timestamp retain engine emission order.
