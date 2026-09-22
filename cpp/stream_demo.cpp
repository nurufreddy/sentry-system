#include "monitor.h"
#include "replay.h"
#include "simulated_sensor.h"

#include <chrono>
#include <iostream>
#include <thread>

using Clock = std::chrono::steady_clock;
using std::chrono::milliseconds;
using std::cout;

int main() {
    Monitor monitor;
    monitor.registerSensor({"north", MonitorConfig{}});
    SimulatedSensor sensor;
    // One common origin: timestamps are elapsed milliseconds, not calendar time.
    const auto start = Clock::now();

    cout << "north registered; waiting for readings..." << std::endl;

    while (true) {
        const auto elapsedMs = std::chrono::duration_cast<milliseconds>(
            Clock::now() - start).count();

        // Check silence without inventing a measurement, even after a late wake.
        for (const auto& event : monitor.advanceTime(elapsedMs)) {
            printEvent(cout, event);
        }

        if (const auto reading = sensor.poll(elapsedMs)) {
            for (const auto& event : monitor.process(*reading)) {
                printEvent(cout, event);
            }
        }
        cout.flush();

        if (sensor.finished()) break;
        std::this_thread::sleep_for(milliseconds{50});
    }

    cout << "Clock demo stopped." << std::endl;
}
