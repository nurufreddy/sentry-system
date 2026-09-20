#include "monitor.h"
#include "replay.h"

#include <iostream>

int main() {
    Monitor monitor;
    monitor.registerSensor({"north", MonitorConfig{}});
    std::cout << "0 ms: north registered, health="
              << healthName(monitor.stateFor("north")->health) << ", no readings\n";

    // Advancing simulation time does not create a sensor measurement.
    for (const auto& event : monitor.advanceTime(999)) printEvent(std::cout, event);
    std::cout << "999 ms: north health="
              << healthName(monitor.stateFor("north")->health) << ", no readings\n";

    for (const auto& event : monitor.advanceTime(1000)) printEvent(std::cout, event);

    // The first valid measurement restores health and establishes the zone.
    for (const auto& event : monitor.process({"north", 1100, 2.0})) {
        printEvent(std::cout, event);
    }
}
