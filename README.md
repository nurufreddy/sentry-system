# Sentry system

A C++/Python learning project for a physical monitoring tower. The current milestone is a **simulation-first C++ monitoring core** with independent sensor states, timestamped replay, duration-based alerts, sensor health, and structured event history.

The long-term direction is multi-sensor tracking, camera integration, and a dashboard. Simulated kilometer-scale distances are test inputs, not demonstrated hardware capability. There is no hardware integration or validated 50 km detection system here.

## Build and test

Run from the repository root. Requires a C++17 compiler, Make, and Python 3 for CLI integration tests. No third-party dependencies.

```bash
make
make test
```

`make test` runs the C++ state-transition checks plus five end-to-end CLI tests. Keep assertions enabled; the test build rejects `-DNDEBUG`. On a system using GCC, use `make CXX=g++`.

Equivalent direct build:

```bash
mkdir -p build
clang++ -std=c++17 -Wall -Wextra -Wpedantic \
  cpp/main.cpp cpp/detector.cpp cpp/monitor.cpp cpp/replay.cpp cpp/tests.cpp \
  -o build/sentry
```

The VS Code default build task now calls `make`. All generated output belongs in `build/`; old `cpp/main` and `.dSYM` outputs are ignored and need not be deleted.

## Run the scenarios

```bash
# Original lesson: one distance at a time, three nearby readings trigger an alert.
./build/sentry
./build/sentry < data/proximity_test.txt

# New mode: explicit timestamps, multiple sensors, and elapsed-duration detection.
make replay

# Synthetic kilometer-scale input and a configurable 6 km monitoring zone.
make long-range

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

After a gap exceeds `max_sample_gap_ms`, the zone becomes unknown even before the missing timeout. Sensors are discovered on their first accepted timestamped measurement; a sensor that has never reported is not yet monitored for silence.

## Event history

`--events NEW_CSV` writes one row per event, including routine observations. Existing files are refused to avoid overwriting an earlier run. Store generated logs under `build/`.

Columns: `timestamp_ms`, `sensor_id`, `event`, `distance_m`, `validity`, `health`, `zone`, `alert_active`, `near_duration_ms`, `message`.

Events include `CHECKING`, `ALERT_STARTED`, `INSIDE`, `OUTSIDE`, `ALERT_CLEARED`, `SENSOR_ERROR`, `SENSOR_MISSING`, `SENSOR_RECOVERED`, and `INPUT_REJECTED`. Timeout rows have no distance; rejected readings retain their supplied timestamps for diagnosis. Non-finite distances are written as textual `nan`/`inf` values with `NON_FINITE` validity. Recovery and its resulting zone/alert transition may appear as two events at the same time.

## Code map

| File | Responsibility |
| --- | --- |
| `cpp/sensor_reading.h` | Shared measurement and validity types |
| `cpp/detector.h/.cpp` | Distance validation and original count-based detector |
| `cpp/monitor.h/.cpp` | Configurable duration detector, sensor state, structured events |
| `cpp/replay.h/.cpp` | Replay/config parsing and event formatting |
| `cpp/main.cpp` | CLI, input/output, selecting the scenario |
| `cpp/tests.cpp` | C++ validation and state-transition checks |
| `tests/test_cli.py` | CLI, replay, history, recovery, and configuration integration checks |
| `data/` | Repeatable example scenarios and simulation configuration |
| `docs/PROGRESS.md` | Milestones, verification history, and next lesson |

## Limits and next steps

This monitor is single-threaded and applies one range/timing configuration to all sensors in a run. A distance reading is not an object track; multiple objects, direction/position, and matching observations across sensors are not implemented. The state map grows with discovered sensor IDs. Event files are local output, not a durable database or distributed log.

Next: inspect a timestamped replay and its CSV together, then add sensor-specific configuration and a registered-sensor health model. Movement estimation, timestamped camera observations, sensor fusion, event storage, and a dashboard follow as separate milestones. Hardware range, terrain coverage, false-alarm rates, and reliability must eventually be established by field measurements.
