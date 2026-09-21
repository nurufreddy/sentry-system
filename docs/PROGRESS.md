# Progress

## Recovery replay walkthrough added — 2026-09-21

Continued from a clean working tree at d862be2, matching cached origin/main. Added data/registered_recovery_replay.txt, `make recovery-replay`, and the **Sensor recovery** dashboard scenario using the existing registered sensor definitions. The replay exercises the existing C++ monitor: north becomes Missing at 1000 ms, south at 1500 ms, both recover on their first valid readings at 1600 ms, north starts an alert after nearby readings span 200 ms at 1800 ms, and clears it on an outside reading at 1900 ms. There are nine events and one alert start. Startup silence is never counted as nearby evidence.

Scenario cards now show their descriptions from the service so the silence-only and recovery examples are distinguishable. README explains the replay row syntax, common millisecond session clock, and expected timeline. AGENTS.md lists the new command. Added one HTTP → C++ → SQLite regression test covering the complete transition sequence, nearby duration starting at zero, per-sensor definitions, and saved-session retrieval. No monitoring algorithm or hardware adapter was added.

Verification: `make recovery-replay` produced the expected transitions with zero rejected records. `make test` passed all C++ checks, ten CLI tests, and seventeen service tests with loopback access; output is in ignored build/recovery-test-results.log. JavaScript syntax and Git whitespace checks passed. Browser verification used a separate database, build/recovery-ui-check.sqlite3, on port 8767. Created a session through the UI, checked health/zones/alerts/actual distance-point counts at 0, 999, 1000, 1500, 1600, 1700, 1800, and 1900 ms, then reloaded the saved session and verified all nine events and final states. Desktop and 390 px mobile captures are in build/recovery-dashboard-desktop.png and build/recovery-dashboard-mobile.png; the mobile page has no horizontal overflow. Browser errors and console output were empty. The test browser and temporary service were stopped; the user's primary history database was not used.

Outstanding: attempted to read the GitHub Actions result for d862be2, but the unauthenticated public API returned HTTP 404. Hosted CI remains unverified; local passing tests do not establish that result. The user can inspect the repository's Actions tab using their account. This work is uncommitted and unpushed; the user's manual-push preference remains in effect.

Exact next step: the user runs `make recovery-replay` and observes why recovery at 1600 ms does not start north's alert until 1800 ms. This walkthrough was implemented and verified by the assistant, but the user has not yet reported running it. After that, design the simulated streaming adapter: one shared monotonic session clock in integer milliseconds, readings delivered over time, and periodic clock ticks during silence. Implement that adapter as a separate milestone; the current dashboard plays saved simulation sessions.

## GitHub workflow corrected — 2026-09-20

Reinspected the repository after the user committed/pushed the branch-sync note: the working tree started clean on local commit 78b2ed9, matching cached origin/main. The newly added workflow still invoked CMake/CTest despite this project having only a Makefile.

Updated .github/workflows/cmake-single-platform.yml in place and named the workflow **Sentry build and tests**. It now checks out the repository and runs `make test` from its root on Ubuntu 24.04, retaining push/pull-request triggers for main. Removed the CMake Release setting and build-directory execution; the Makefile's assertion-enabled C++17 flags remain in use. Added read-only repository permissions and a ten-minute job timeout. README and AGENTS.md document the CI path and expected Actions result. Application code was not changed.

Verification: parsed the workflow YAML and confirmed its build command; forced a local rebuild with `make -B test`, which passed all C++ checks and ten CLI tests. The sandbox prevented the service tests from opening loopback ports, so those sixteen tests were rerun with the required access and passed. Logs are in ignored build/ci-validation.log and build/ci-service-validation.log. Inspected GitHub's official Ubuntu 24.04 runner software list for Clang/Python availability, and an independent read-only review found no Linux-specific issue in the current tests. Local validation does not establish a GitHub-hosted pass.

No commit or push was performed. Exact next step: the user commits/pushes this workflow fix and checks **Sentry build and tests** in GitHub Actions. Once the hosted result is confirmed, return to the registered-sensor first-reading recovery lesson, followed by designing a simulated streaming adapter.

## Rejected push reconciled — 2026-09-20

The user ran `make test`, committed the registry/dashboard milestone as 4154a23, and attempted a push. All C++ checks, ten CLI tests, and sixteen service tests passed. GitHub rejected the push because remote main had gained 81a2537, which adds .github/workflows/cmake-single-platform.yml.

Fetched origin and rebased the unpublished local commit onto origin/main without conflicts. The local milestone is now 5611f1d; its application changes are unchanged. Verified zero remote-only commits and one local-only commit after the rebase. No push was performed; the user will run it. This progress note is a separate uncommitted documentation update.

Outstanding issue: the newly received GitHub workflow invokes CMake/CTest, but this repository has a Makefile and no CMakeLists.txt. It needs to be aligned with the existing `make test` build before hosted checks can succeed. The workflow was preserved as received during this Git-only reconciliation. No tests were repeated because the application files did not change.

Exact next step: commit this progress note and push the reconciled branch normally, then adapt the GitHub workflow to the project's actual build. The next engineering lesson remains startup silence, first-reading recovery, and a simulated streaming adapter.

## Registered sensors in saved dashboard sessions — 2026-09-20

At the user's request, connected the replay registry to the Python service, SQLite history, and browser dashboard. The earlier registry CLI work was still uncommitted when this step began; it and the existing newline-only replay edit were preserved.

Implemented:

- Added the **Expected sensors** dashboard scenario using the existing registry and ticks-only replay. The service copies registry bytes alongside replay/config/engine snapshots and passes the copy to C++ through `--sensors`. Saved metadata includes each sensor's effective configuration and registration time plus the registry SHA-256 hash, derived from the validated snapshots.
- Added compatible SQLite columns for sensor definitions and registry hash. Older sessions retain their original configuration/events, with empty definitions and a null registry hash. Explicit INSERT columns support both migrated and newly created databases.
- Successful sessions with zero events are saved, including sessions that end before a timeout and empty replays with duration 0. CSV remains an event log and can contain only its header.
- The dashboard shows expected sensors at their registration time with Unknown health and no reading, without inventing events. The count is labeled Known sensors. Sensor cards show individual settings and distinguish Awaiting first reading from a stale measurement.
- Freshness checks, plot range, gap breaks, and zone boundaries use each sensor's saved configuration. Multiple boundaries appear as separate dashed lines; choosing a sensor filters both events and the plot. Older/unlisted sensors use the session defaults. Zero-duration sessions disable playback controls.
- Updated README and AGENTS.md with the current API, controls, migration behavior, and next lesson.

Verification:

- `make test` passed all C++ checks, ten CLI tests, and sixteen service tests. Service coverage includes registry snapshot consistency during source edits, existing-schema migration, persistence, invalid/missing registries, independent settings, and zero-event sessions. Output is in ignored build/registry-dashboard-test-results.log. JavaScript syntax and whitespace checks passed.
- Browser: created and reopened an Expected sensors session through the real API. At 0/999 ms both sensors were Unknown with zero displayed events/points; at 1000 ms only north was Missing; at 1500 ms both were Missing. The original ten sessions and 183 events were preserved; one verified scenario added one session and two events.
- In a separate disposable history database populated through the actual engine, verified north stale while south stayed healthy under different sample-gap settings, selected-sensor chart scales and line breaks, and zero-event/zero-duration display. This test service was stopped afterward; main history was not used for those fixtures.
- Checked desktop and 390 px mobile layout; mobile page width stayed 390 px. Browser error checks were empty. Screenshots are in ignored build/registry-dashboard-desktop.png and build/registry-dashboard-mobile.png. An independent code review found no blocking issues.

The updated local service remains running at http://127.0.0.1:8765. Existing history was preserved. No commit or push was performed. There is still no physical sensor input or verified sensing range.

Exact next lesson: run Expected sensors and explain why its sensor count is two at time 0 while its event count is zero. Then extend a registered replay with a first valid measurement and trace recovery through the engine, saved history, and display before designing a simulated streaming-input adapter with an explicit monotonic session clock.

## Sensor registry replay completed — 2026-09-20

Continued the requested next implementation step: expected sensor definitions can now be loaded from a file before replay begins. At the start of this step, local main and cached origin/main pointed to registration milestone 55fa4b6; the only existing working-tree edit was the user's newline-only change in data/timestamped_replay.txt. That edit was preserved.

Implemented:

- Added `loadSensorRegistry()` in cpp/replay.h/.cpp. Each `[sensor_id]` section starts from replay defaults and applies optional overrides using the same six configuration keys as the global config. Blank lines, comments, CRLF, and empty registries are supported. Completed profiles are validated after parsing, so settings can appear in any order.
- Added `--sensors FILE` to replay mode. The entire registry is loaded and validated before event-log creation, and all expected sensors are registered at session time 0. Invalid IDs, malformed sections/settings, duplicates, and invalid values produce line diagnostics and fail with exit status 1. Unknown reading IDs remain automatically discoverable using global replay settings.
- Added data/registered_sensors.conf, data/silent_sensors_replay.txt, and `make registered-replay`. The example has no measurements: ticks cause north to become Missing at 1000 ms and south at 1500 ms, with no invented distance, nearby alert, or repeated missing event.
- Updated help, README, and AGENTS.md with the command, file format, inheritance rules, and current scope.

Verification: the warning-enabled C++17 build and `make registered-replay` succeeded with the expected two missing events and zero rejected records. `make test` passed all C++ checks, ten CLI tests, and eleven service tests. Five new CLI tests cover startup silence, first-reading recovery, unlisted sensor defaults, independent config inheritance across option/section order, invalid registries before CSV creation, and CLI argument validation. Additional scoped parser smoke checks covered CRLF, bad streams, and invalid supplied defaults. Full-suite output is in ignored build/registry-replay-test-results.log.

Current scope: the registry works through the replay CLI and C++ API. Dashboard scenarios still use the existing global configuration and do not load or persist sensor definitions. No service/browser code, stored sessions, or physical inputs were changed. No commit or push was performed.

Exact next step: have the user run `make registered-replay` and inspect the two independent timeout events. Then integrate a registry-backed scenario into the Python service: snapshot the registry with the replay/config, save the effective sensor definitions with the session, and use those definitions in the dashboard to show expected-but-silent sensors from time 0 and apply their individual display settings. Keep existing saved sessions compatible.

## Sensor registration completed — 2026-09-19

The user asked to continue with the next implementation step. Connected `SensorDefinition` through `Monitor::registerSensor`, which validates the ID/settings, rejects already known IDs without replacing state, and stores a copy of the configuration alongside registration time and live state. Registration uses the current shared session clock and leaves `lastReadingMs` empty until a reading arrives.

Implemented:

- Never-reported sensors become Missing when elapsed time since registration reaches their missing timeout. After the first reading, silence is measured from the latest accepted reading timestamp. Registration itself does not emit a measurement or advance time.
- Each sensor's range validation, zone boundary, required nearby duration, sample gap, and missing timeout use its own configuration. Existing replay inputs continue automatically discovering IDs with the monitor constructor's settings.
- Empty last-reading optionals are handled in both reading validation and clock advancement. Registration time never counts toward nearby detection duration. First readings at registration time are accepted; a valid first reading at the missing deadline produces Missing followed by Recovered, consistent with the existing clock-before-reading order.
- Added cpp/registration_demo.cpp and `make registration-demo`, using the actual monitor and event formatter. Its output shows north Unknown at 0/999 ms, Missing at 1000 ms, and Recovered/Outside after its first valid reading at 1100 ms.
- README explains the API, clock behavior, individual settings, example command, and current integration limits. AGENTS.md records the next incremental milestone.

Verification: `make registration-demo` compiled without diagnostics and produced the expected transitions. `make test` rebuilt the main engine without diagnostics; all C++ checks (including new registration cases), five CLI tests, and eleven service tests passed. Tests cover timeout boundaries, first-reading recovery, invalid first readings, late registration, extreme clock values, invalid/duplicate registration, independent settings, and automatic-discovery compatibility. Results are recorded in ignored build/registration-test-results.log. An independent code review found no blocking issues.

Current scope: registration is available in the C++ API and standalone example. Replay files and dashboard scenarios do not yet load a registry; the dashboard still uses one configuration per run. No browser files, stored sessions, or physical sensor adapters were changed. Existing user changes were preserved. No commit or push was performed.

Exact next step: run the registration example with the user and explain why registration time differs from last-reading time. Then load expected sensor definitions at the replay input boundary so a replay containing only clock ticks can report a registered sensor missing. Follow with saving those definitions in sessions and showing silent sensors/individual settings in the dashboard.

## Sensor definition added — 2026-09-19

Reinspected the tutoring instructions, monitor header/implementation, and Git status. The monitor still discovers sensors on their first reading and applies one configuration to every sensor. A sensor that never reports cannot currently become Missing.

At the user's explicit request, added `SensorDefinition` immediately after `MonitorConfig` in cpp/monitor.h, containing `std::string sensorId` and `MonitorConfig config`. This separates a sensor's declared identity/rules from its changing `SensorState`. The type is not yet used by the monitor; runtime registration and individual sensor settings remain future work.

Next functional step: register expected sensors and track silence before their first reading, then apply each definition's configuration. Guard empty `lastReadingMs` values in both `advanceTime` and `process`; record registration time separately instead of inventing a received measurement. Preserve existing replay behavior. Verify timeout boundaries and recovery on the first valid reading.

Verification: `make test` rebuilt with C++17 warning flags without diagnostics; all C++ checks, five CLI tests, and eleven service tests passed. Updated this progress note and preserved the existing edit to data/timestamped_replay.txt. No commit or push was performed.

Follow-up: the user independently ran `make test` and reported all checks passing. A subsequent runtime check confirmed python/sentry_server.py is running and GET http://127.0.0.1:8765/api/health returns `{"status":"ready","mode":"simulation"}`. No build/sentry process was present at that check; the service invokes it for scenario runs. SensorDefinition remains a declaration only, with registration still the next functional step. No application changes or additional tests were performed for this status check.

## Local platform completed — 2026-09-19

The user requested implementation of the platform, then asked to continue. Built a local browser console on top of the existing C++ engine. No application dependencies were added: the service uses Python's standard library and SQLite; the UI uses plain HTML, CSS, and JavaScript.

Completed:

- `make dashboard` builds the engine and starts the loopback HTTP service at http://127.0.0.1:8765.
- The browser runs either supplied scenario through the real C++ executable. Successful runs and ordered events are stored atomically in build/sentry.sqlite3, with separate session IDs, effective configuration, creation times, and source/engine hashes.
- Each execution uses temporary copies of the replay, configuration, and executable so edits during a run cannot mislabel saved results. Session duration includes silent final ticks even when they emit no events.
- Added saved-session selection, URL-addressable sessions, play/pause, speed selection, timeline scrubbing, sensor cards, alert/health counts, a responsive distance plot, event filters, and complete-session CSV export.
- Plot lines break at invalid readings and excessive gaps. The display marks samples stale between recorded events using the saved max-gap setting; it does not invent alert/missing/recovery events. There is no position map because readings have no bearing/location data.
- The API permits only fixed scenario IDs, rejects unexpected paths/arguments, checks local Host/Origin headers, limits request size, times out engine execution, serializes replay jobs, and reports failures without saving a completed session.
- README documents the application layers, commands, API, storage, controls, and limitations. AGENTS.md records the new workflow and preserves the user's manual-push preference.

Verification:

- C++ checks and five CLI integration tests passed. Eleven additional HTTP/service tests passed, covering actual engine execution, SQLite persistence, isolated sessions, export, invalid requests, missing engine, input snapshots, and trailing silence.
- Browser verification with agent-browser: page loads, both scenarios run, sessions reopen after a service restart, play/pause and scrubbing work, sensor/event filters narrow the table, and a filtered-view download still exports all 18 long-range events.
- At 2600 ms the browser correctly displays one active alert, two missing sensors, and unknown zones. At 2430 ms it displays stale measurements without clearing the active alert.
- Checked desktop and 390 px mobile layouts; mobile document width equals viewport width. Browser error and console checks were empty. Verification screenshots and CSV exports live under ignored build/.
- A second agent reviewed service persistence and input consistency; both findings were fixed with regression tests. No remaining actionable findings in that review.

Delivery: changes are intentionally uncommitted and unpushed. The existing user edit that removes the final newline from data/timestamped_replay.txt was preserved. No existing history, binaries, or user files were deleted. The development service remains running for the user; stop it with Ctrl+C in its terminal. Use `make dashboard` to restart later.

Exact next lesson: follow a browser Run scenario request through /api/runs to the C++ subprocess, then the SQLite transaction and rendered events. After the user understands this path, implement registered sensors with per-sensor configuration and a real input-adapter boundary. Camera input, object tracking/fusion, live stations, authentication/deployment, and verified long-range hardware remain future milestones.

## Delivery and Git preference

Monitoring-core commit 5a84c7c was pushed to origin/main and the remote hash was verified. The user subsequently requested to perform future pushes personally. Provide push commands instead of executing them. Recorded this preference in AGENTS.md; these documentation updates are left uncommitted and unpushed. No application changes or new tests were needed. The next engineering lesson remains the long-range replay walkthrough below.

## Current milestone — 2026-09-18

The user explicitly asked for a larger implementation and to commit/push today's work. Built the reusable C++ monitoring core with timestamped multi-sensor replay, duration alerts, configurable ranges, sensor-health handling, and CSV event history. The original distance-only lesson remains available with unchanged replay output.

Current commands: `make`, `make test`, `make replay`, and `make long-range`. The old single-source compiler command in historical entries below no longer builds the complete project. See README.md for the updated manual compiler command.

Completed:

- Extracted validation and the original detector into detector.h/.cpp; moved tests out of main.cpp.
- Added Monitor with independent state per sensor, a shared session clock, numeric validity, health, zone certainty, and structured events. New-mode process() accepts a reading by value and returns events; validity is recorded in events rather than written back into the caller's object. The legacy detector retains its mutable reference interface.
- Duration detection requires a later inside sample at or beyond the duration threshold, with no excessive inter-sample gap. Invalid data and gaps reset pending streaks but retain active alerts. Only a valid outside reading clears an alert.
- Added strict timestamped replay, explicit TICK records, configuration validation, recoverable row errors with line numbers, and CSV history that refuses an existing output file.
- Added default and synthetic long-range scenarios. The latter uses a 6 km zone and a 10 km numeric acceptance limit, strictly as simulation assumptions.
- Added Makefile and updated the pre-existing VS Code build task to compile the complete project into build/. Added an exact ignore rule for cpp/main. No existing generated files were deleted.
- Updated README with architecture, commands, clock semantics, event schema, behavior, and limitations. Git delivery to origin/main is authorized by the user; stage source/docs/config/tests only, never generated output.

Checks completed:

- `make test`: warning-enabled C++17 build without diagnostics, all legacy and new C++ checks, and all five Python standard-library CLI integration tests passed.
- Original nine-reading replay compared byte-for-byte against the pre-refactor baseline: identical output.
- Both `make replay` and `make long-range` succeeded with zero rejected records and expected alert/error/missing/recovery transitions.
- AddressSanitizer and UndefinedBehaviorSanitizer build: all C++ and CLI checks passed without reported issues.
- `git diff --check` passed. Fetched origin/main before implementation; no upstream commits required merging at that point.

Exact next lesson: run `make long-range` together and follow north through CHECKING → ALERT_STARTED → SENSOR_ERROR → SENSOR_RECOVERED → SENSOR_MISSING → ALERT_CLEARED. Explain why validity, health, zone certainty, and alert state are separate. Then design registered sensors with per-sensor configuration and health tracking before their first reading; do not jump directly to hardware or a dashboard.

## Initial verification on 2026-09-18

- Read cpp/main.cpp, README.md, .gitignore, data/proximity_test.txt, and .vscode/tasks.json. No existing AGENTS.md was found in the repository or ancestor directories.
- Built with `clang++ -std=c++17 -Wall -Wextra cpp/main.cpp -o build/sentry`; succeeded without diagnostics.
- `./build/sentry --test` succeeded: `All monitor checks passed.` Assertions were enabled.
- Replay succeeded with the existing nine readings: outside, checking 1/3, outside, checking 1/3, checking 2/3, alert started, remains inside, sensor error, alert cleared.
- Source accepts distances from 0.02 through 4.0 inclusive; below 1.0 is nearby. Three consecutive valid nearby readings trigger an alert; the count saturates at three. Invalid range readings reset the count and preserve the alert. Valid outside readings clear it.
- Git main HEAD is `43559fb` (Add distance monitor replay and automated checks), matching the cached origin/main. No network fetch was performed, so current remote state is unverified. Application source was already committed and was not edited this session.

## Existing generated files and local work

- .vscode/tasks.json is untracked. Its active-file build writes beside the source, explaining cpp/main and cpp/main.dSYM.
- cpp/main is an untracked Mach-O arm64 executable and is not ignored. Keep it out of commits; a targeted ignore rule or task adjustment remains outstanding.
- cpp/main.dSYM exists with debug symbols and is ignored by `*.dSYM/`. build/ is ignored. No files were deleted or existing user files modified.
- Added AGENTS.md and this progress document. No commit or push was made.

## Limitations

- No hardware integration or demonstrated long-range performance. Timestamped mode uses explicit session time; there is no live scheduling adapter. EOF does not advance time. Sensor health checks require calls to advanceTime or incoming readings.
- One configuration applies to all sensors in a run. Only sensors that have reported are known. State storage grows with sensor IDs. The API is single-threaded; future adapters must serialize access.
- Numeric validation cannot establish measurement accuracy. Continuity between sufficiently close observations is assumed. Tests do not establish field reliability or detection probability.
- Legacy input intentionally still stops at nonnumeric input; timestamped replay reports bad rows, continues, and returns a nonzero status. Unparseable rows are diagnostics, not structured measurement events.
- Local CSV event history is implemented; durable storage, live networking, camera vision, multiple-object tracking, sensor fusion, and the dashboard remain future work. Larger sensor-range settings do not create physical sensing capability.

## Structured-reading definitions completed

The user explicitly requested that the assistant write this change. Added ReadingValidity and SensorReading in cpp/main.cpp after the using declarations and before processReading, with a comment documenting the timestamp clock. This authorization applied to this requested step; continue tutoring incrementally.

Rebuilt using the documented C++17 command with -Wall -Wextra: succeeded without diagnostics. Existing automated checks passed, and all nine replay readings produced the expected statuses. The new types are not used by the detector yet. No commit or push was made. The added definitions are:

```cpp
enum class ReadingValidity {
    Unknown,
    Valid,
    OutOfRange
};

struct SensorReading {
    string sensorId;
    long long timestampMs = 0;
    double distanceMeters = 0.0;
    ReadingValidity validity = ReadingValidity::Unknown;
};
```

Timestamp contract: integer milliseconds since the start of a simulation/replay session, from one shared nondecreasing session clock; zero is the session start, not Unix time. Replay will supply explicit timestamps. A future live adapter should use a monotonic clock mapped to the session origin. No elapsed-time logic is introduced yet.

Unknown means validation has not occurred; Valid means a finite distance within the simulation range; OutOfRange means a finite distance outside it. The later validation step adds NonFinite for NaN and infinity. Type declarations alone perform no validation. Malformed input handling remains future work. Sensor validity is distinct from whether an object is nearby.

## Example reading completed

At the user's explicit request, added one example SensorReading in main after the startup message. It sets sensorId to front, timestampMs to 500, and distanceMeters to 0.8 using dot member access, then prints those fields. Validity retains its default Unknown value. The timestamp is a fixed simulated example, not measured elapsed time. The example is not fed to the detector.

Verification: rebuilt with the documented C++17 warning flags without diagnostics; existing tests passed; replay printed `Example reading: sensor front, time 500 ms, distance 0.8 meters` followed by all nine expected detection statuses. No commit or push was made.

The user confirmed the example step is done. Reinspection confirmed the saved example. No application changes or repeat tests were performed on this follow-up.

## Distance validation completed

The user requested "add all" for the proposed validation step. Added <cmath>, NonFinite, and validateDistance(double), which rejects non-finite values before checking the inclusive 0.02–4.0 meter range. The example now assigns the returned status and prints `Example distance is valid`.

Added focused assertions to runTests for both accepted endpoints, a typical valid measurement, values below/above the range, 129, NaN, and positive/negative infinity. <limits> supplies the special values for these tests.

Verification: C++17 build with -Wall -Wextra succeeded without diagnostics. All new validation assertions and existing detection assertions passed. Replay displayed the validity confirmation and all nine expected detection statuses. No commit or push was made.

## Shared validation completed

Completed the validator integration when the user asked to continue following the assistant-applied validation step. processReading now uses `validateDistance(distanceMeters) != ReadingValidity::Valid` and no longer duplicates sensor range limits. NaN now reports sensor error and preserves an active alert instead of falling through to the outside-zone path.

Added a small array of invalid distances and a range-based for loop in runTests. Each case (below minimum, above maximum, NaN, positive/negative infinity) checks interruption of a pending streak, a fresh streak after recovery, preservation of an active alert, and clearing on a later valid outside reading. These calls test detector behavior directly, independently of stream parsing.

Verification: warning-enabled C++17 build succeeded without diagnostics; all assertions passed; replay retained its nine expected detection statuses. `git diff --check` passed. No commit or push was made.

## Structured detector input completed

At the user's request to add the next step, changed processReading to accept `SensorReading& reading`. It recomputes and stores validity on each call, then uses reading.distanceMeters for proximity detection. The reference is mutable because the function updates the caller's validity field; const would forbid that update. Previously stored validity is never trusted after the distance changes.

Replaced the standalone startup example with actual structured input: sensor front, timestamps starting at zero and advancing 100 ms for each parsed numeric sample, including out-of-range samples. Both keyboard input and distance-only replay use this deterministic simulated clock. It is an assumed sampling interval, not wall-clock time, and the output labels it as simulated. Detection still uses three consecutive readings. This is a single-sensor stream; per-sensor detector state is future work.

Migrated existing detector assertions to pass a SensorReading and added checks for validity updates, recovery to Valid after bad data, and preservation of sensor ID, timestamp, and measured distance. Warning-enabled C++17 build passed without diagnostics; all assertions passed; the nine replay readings retained expected statuses and displayed timestamps 0 through 800 ms. No commit or push was made.

## Exact next step

The shared reading header extraction is now complete (see below). Next, teach function declarations versus definitions and move validateDistance/processReading into a detector header/source pair, updating the build command to compile both source files. Explicit timestamp replay and duration detection follow later. Timestamp/ID validation, per-sensor state, and generated-file ignore/task cleanup remain outstanding.

## Long-term direction: Anduril-inspired monitoring

The user explored 200 m, kilometer-scale sensing, then requested a 50 km system and said to do the same as Anduril. Preserve the incremental tutoring approach and existing repository. Interpret this as an architectural direction for sensing, tracking, and monitoring, not evidence that current hardware or software can achieve those ranges. One tower versus a sensor network, radius versus boundary length, terrain, budget, and target-specific detection requirements remain unresolved.

Public reference: [Anduril Lattice development principles](https://developer.anduril.com/guides/concepts/principles) describes local processing, tolerance of intermittent connectivity, and shared data models. This informs our design; no Anduril SDK integration or hardware purchase is selected.

Proposed phases (future work, not implemented):

1. Reusable C++ sensing core: shared reading type, validation, and detector modules. Keep current behavior and assertions while separating files.
2. Time and sensor health: explicit timestamp replay, documented clock rules, duration detection, missing-data states, configuration, and structured events.
3. Multiple simulated sensors and objects: per-sensor state, positions/directions, noisy observations, track IDs and movement estimation. A distance alone cannot establish map position or associate multiple objects.
4. Python camera processing and sensor fusion: combine observations that plausibly belong to the same object, retaining timestamps, uncertainty, and source IDs.
5. Event history and dashboard: show tracks, sensor health, coverage gaps, and stale data. Stations should continue local recording when the network is unavailable.
6. Hardware adapters and measured field trials: establish target-specific detection performance, false alarms, latency, and coverage. Larger simulated coverage is not a hardware range claim.

Immediate lesson: create cpp/sensor_reading.h containing ReadingValidity and SensorReading, use std::string within the header, add an include guard, include the header from main.cpp, and remove only the moved definitions. Do this one extraction before moving validation/detection functions. No application files changed during this planning follow-up; existing source was inspected, and no tests were rerun because only documentation changed. The last successful checks remain the structured-input build/tests/replay above.

## Shared reading header completed

The user requested implementation of the proposed extraction. Created cpp/sensor_reading.h with an include guard, its own <string> include, ReadingValidity, and SensorReading using std::string. main.cpp now includes the header and no longer duplicates these definitions. The detector and validation functions remain in main.cpp for the next lesson. The build command is unchanged because the new file is a header.

Verification: documented C++17 build succeeded without warnings; all existing assertions passed; replay retained all nine expected statuses and simulated timestamps 0–800 ms. `git diff --check` passed. No commit, push, or generated-file cleanup was performed. Long-term phases remain planned, not implemented.
