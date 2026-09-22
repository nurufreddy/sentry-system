#include "monitor.h"
#include "replay.h"
#include "simulated_sensor.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <iostream>
#include <optional>
#include <thread>

using Clock = std::chrono::steady_clock;
using std::chrono::milliseconds;
using std::cout;

int main() {
    const SimulatedSensorConfig southConfig{
        "south", {2.5, 2.4, 2.3, 2.2, 2.1, 2.0, 2.2, 2.4}, 0, 250
    };
    std::array<SimulatedSensor, 2> sensors{
        SimulatedSensor{}, SimulatedSensor{southConfig}
    };
    const MonitorConfig monitorConfig;
    Monitor monitor(monitorConfig);
    for (const auto& sensor : sensors) {
        monitor.registerSensor({sensor.sensorId(), monitorConfig});
    }
    // One common origin: timestamps are elapsed milliseconds, not calendar time.
    const auto start = Clock::now();
    std::optional<long long> streamsFinishedAtMs;
    const long long observationDurationMs = monitorConfig.missingAfterMs;

    cout << "north and south registered; starting simulated streams..." << std::endl;

    while (true) {
        const auto elapsedMs = std::chrono::duration_cast<milliseconds>(
            Clock::now() - start).count();

        // Check silence without inventing a measurement, even after a late wake.
        for (const auto& event : monitor.advanceTime(elapsedMs)) {
            printEvent(cout, event);
        }

        // All adapters see this iteration's time; the monitor calls stay serialized.
        for (auto& sensor : sensors) {
            if (const auto reading = sensor.poll(elapsedMs)) {
                for (const auto& event : monitor.process(*reading)) {
                    printEvent(cout, event);
                }
            }
        }
        cout.flush();

        if (!streamsFinishedAtMs && std::all_of(sensors.begin(), sensors.end(),
                [](const SimulatedSensor& sensor) { return sensor.finished(); })) {
            streamsFinishedAtMs = elapsedMs;
            cout << "Both simulated streams finished; observing silence for "
                 << observationDurationMs << " ms..." << std::endl;
        }

        // Let the monitor check the final timeout before ending observation.
        if (streamsFinishedAtMs && elapsedMs - *streamsFinishedAtMs >= observationDurationMs) break;
        std::this_thread::sleep_for(milliseconds{50});
    }

    cout << "Observation complete; stream demo stopped." << std::endl;
}
