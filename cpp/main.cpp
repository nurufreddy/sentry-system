#include "detector.h"
#include "monitor.h"
#include "replay.h"

#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

using std::cin;
using std::cout;
using std::string;

void runTests();

namespace {
void usage() {
    cout << "Usage:\n"
         << "  sentry                         Legacy distance input on stdin\n"
         << "  sentry --test                  Run all automated checks\n"
         << "  sentry --replay FILE [--config FILE] [--sensors FILE] [--events NEW_CSV]\n"
         << "\nReplay rows: timestamp_ms sensor_id distance_m, or TICK timestamp_ms.\n"
         << "Sensor registry: [sensor_id] sections with optional key=value settings.\n"
         << "Timestamps use a shared simulated session clock, not calendar time.\n";
}

int runLegacy() {
    int consecutiveNearReadings = 0;
    bool alertActive = false;
    cout << "Sentry system started\n";
    SensorReading reading;
    reading.sensorId = "front";
    const long long sampleIntervalMs = 100;
    cout << "Simulated clock: 100 ms per reading, starting at 0 ms.\n";
    cout << "Enter distances in meters. Type q to quit.\n";
    while (cin >> reading.distanceMeters) {
        const string status = processReading(reading, consecutiveNearReadings, alertActive);
        cout << "Sensor: " << reading.sensorId
             << " | Simulated time: " << reading.timestampMs << " ms\n";
        cout << "Distance: " << reading.distanceMeters << " meters\n";
        cout << status << "\n\n";
        if (reading.timestampMs > std::numeric_limits<long long>::max() - sampleIntervalMs) {
            throw std::overflow_error("Simulated clock exhausted");
        }
        reading.timestampMs += sampleIntervalMs;
    }
    cout << "Input ended. Sentry system stopped.\n";
    return 0;
}

int runReplay(const string& replayPath, const string& configPath,
              const string& sensorsPath, const string& eventsPath) {
    MonitorConfig config;
    if (!configPath.empty()) {
        std::ifstream file(configPath);
        if (!file) throw std::runtime_error("Cannot open config: " + configPath);
        config = loadConfig(file);
    }
    Monitor monitor(config);
    std::vector<SensorDefinition> sensors;
    if (!sensorsPath.empty()) {
        std::ifstream file(sensorsPath);
        if (!file) throw std::runtime_error("Cannot open sensor registry: " + sensorsPath);
        // Validate the entire registry before processing readings or creating a log.
        sensors = loadSensorRegistry(file, config);
        for (const auto& sensor : sensors) monitor.registerSensor(sensor);
    }
    std::ifstream input(replayPath);
    if (!input) throw std::runtime_error("Cannot open replay: " + replayPath);
    std::ofstream log;
    if (!eventsPath.empty()) {
        if (std::filesystem::exists(eventsPath)) {
            throw std::runtime_error("Event file already exists; choose a new path: " + eventsPath);
        }
        log.open(eventsPath);
        if (!log) throw std::runtime_error("Cannot create event file: " + eventsPath);
        writeEventHeader(log);
    }
    cout << (sensorsPath.empty() ? "Timestamped simulation: range " : "Replay default settings: range ")
         << config.minDistanceMeters << ".."
         << config.maxDistanceMeters << " m, zone < " << config.zoneMeters
         << " m, required duration " << config.requiredDurationMs << " ms.\n";
    cout << "Simulation settings do not establish hardware range.\n";
    if (!sensorsPath.empty()) {
        cout << "Expected sensors registered at 0 ms: " << sensors.size() << ".\n";
        for (const auto& sensor : sensors) {
            cout << "  " << sensor.sensorId << ": zone < " << sensor.config.zoneMeters
                 << " m, missing after " << sensor.config.missingAfterMs << " ms.\n";
        }
    }
    string line;
    std::size_t lineNumber = 0;
    std::size_t rejected = 0;
    while (std::getline(input, line)) {
        ++lineNumber;
        try {
            const auto record = parseReplayLine(line);
            if (!record) continue;
            const auto events = record->reading ? monitor.process(*record->reading)
                                                : monitor.advanceTime(record->timestampMs);
            for (const auto& event : events) {
                printEvent(cout, event);
                if (log.is_open()) writeEventCsv(log, event);
                if (event.type == EventType::InputRejected) {
                    ++rejected;
                    std::cerr << "Replay line " << lineNumber << ": " << event.message << '\n';
                }
            }
        } catch (const std::invalid_argument& error) {
            ++rejected;
            std::cerr << "Replay line " << lineNumber << ": " << error.what() << '\n';
        } catch (const std::out_of_range& error) {
            ++rejected;
            std::cerr << "Replay line " << lineNumber << ": number out of range: " << error.what() << '\n';
        }
        if (log.is_open() && !log) throw std::runtime_error("Failed to write event history");
    }
    if (input.bad()) throw std::runtime_error("Failed to read replay");
    if (log.is_open()) {
        log.flush();
        if (!log) throw std::runtime_error("Failed to flush event history");
    }
    cout << "Replay ended; rejected records: " << rejected << ".\n";
    return rejected == 0 ? 0 : 2;
}
}

int main(int argc, char* argv[]) {
    try {
        if (argc == 1) return runLegacy();
        if (argc == 2 && string(argv[1]) == "--test") {
            runTests();
            return 0;
        }
        if (argc == 2 && string(argv[1]) == "--help") {
            usage();
            return 0;
        }
        string replayPath, configPath, sensorsPath, eventsPath;
        for (int i = 1; i < argc; ++i) {
            const string option = argv[i];
            string* destination = nullptr;
            if (option == "--replay") destination = &replayPath;
            else if (option == "--config") destination = &configPath;
            else if (option == "--sensors") destination = &sensorsPath;
            else if (option == "--events") destination = &eventsPath;
            else throw std::invalid_argument("Unknown option: " + option);
            if (!destination->empty() || i + 1 >= argc) {
                throw std::invalid_argument("Duplicate option or missing value: " + option);
            }
            *destination = argv[++i];
            if (destination->empty() || destination->rfind("--", 0) == 0) {
                throw std::invalid_argument("Missing value: " + option);
            }
        }
        if (replayPath.empty()) throw std::invalid_argument("--config, --sensors and --events require --replay");
        return runReplay(replayPath, configPath, sensorsPath, eventsPath);
    } catch (const std::exception& error) {
        std::cerr << "Error: " << error.what() << '\n';
        return 1;
    }
}
