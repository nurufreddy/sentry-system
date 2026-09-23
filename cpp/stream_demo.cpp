#include "monitor.h"
#include "replay.h"
#include "simulated_sensor.h"

#include <algorithm>
#include <array>
#include <cerrno>
#include <chrono>
#include <csignal>
#include <iomanip>
#include <iostream>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <system_error>
#include <thread>
#include <utility>

#include <fcntl.h>
#include <unistd.h>

using Clock = std::chrono::steady_clock;
using std::chrono::milliseconds;
using std::cout;

namespace {
volatile std::sig_atomic_t stopSignal = 0;

void requestStop(int signal) {
    stopSignal = signal;
}

std::array<SimulatedSensorConfig, 2> sourceConfigs() {
    return {SimulatedSensorConfig{},
            SimulatedSensorConfig{"south", {2.5, 2.4, 2.3, 2.2, 2.1, 2.0, 2.2, 2.4}, 0, 250}};
}

void describe() {
    const MonitorConfig config;
    const auto sources = sourceConfigs();
    const auto writeConfig = [&] {
        cout << "{\"min_distance_m\":" << config.minDistanceMeters
             << ",\"max_distance_m\":" << config.maxDistanceMeters
             << ",\"zone_m\":" << config.zoneMeters
             << ",\"required_duration_ms\":" << config.requiredDurationMs
             << ",\"max_sample_gap_ms\":" << config.maxSampleGapMs
             << ",\"missing_after_ms\":" << config.missingAfterMs << '}';
    };
    cout << std::setprecision(17) << "{\"profile\":\"two-sensor\",\"timestamp_unit\":\"ms\",\"config\":";
    writeConfig();
    cout << ",\"sensors\":[";
    for (std::size_t i = 0; i < sources.size(); ++i) {
        if (i) cout << ',';
        cout << "{\"sensor_id\":\"" << sources[i].sensorId << "\",\"registered_at_ms\":0,\"config\":";
        writeConfig();
        cout << '}';
    }
    cout << "],\"sources\":[";
    for (std::size_t i = 0; i < sources.size(); ++i) {
        if (i) cout << ',';
        const auto& source = sources[i];
        cout << "{\"sensor_id\":\"" << source.sensorId << "\",\"first_reading_ms\":" << source.firstReadingMs
             << ",\"sample_interval_ms\":" << source.sampleIntervalMs << ",\"distances_m\":[";
        for (std::size_t j = 0; j < source.distancesMeters.size(); ++j) {
            if (j) cout << ',';
            cout << source.distancesMeters[j];
        }
        cout << "]}";
    }
    cout << "]}\n";
}

// Exclusive creation protects existing history, including symlink targets.
class EventCsvLog {
public:
    explicit EventCsvLog(const std::string& path) : path_(path) {
        descriptor_ = ::open(path.c_str(), O_WRONLY | O_CREAT | O_EXCL, 0666);
        if (descriptor_ < 0) {
            throw std::system_error(errno, std::generic_category(),
                                    "Cannot create event file: " + path_);
        }
    }

    EventCsvLog(const EventCsvLog&) = delete;
    EventCsvLog& operator=(const EventCsvLog&) = delete;
    ~EventCsvLog() {
        if (descriptor_ >= 0) ::close(descriptor_);
    }

    void writeHeader() {
        std::ostringstream row;
        writeEventHeader(row);
        write(row.str());
    }

    void append(const MonitorEvent& event) {
        std::ostringstream row;
        writeEventCsv(row, event);
        write(row.str());
    }

    void finish() {
        const int descriptor = std::exchange(descriptor_, -1);
        if (::close(descriptor) < 0) {
            throw std::system_error(errno, std::generic_category(),
                                    "Cannot close event file: " + path_);
        }
    }

private:
    void write(const std::string& row) {
        std::size_t offset = 0;
        while (offset < row.size()) {
            const auto written = ::write(descriptor_, row.data() + offset, row.size() - offset);
            if (written < 0 && errno == EINTR) continue;
            if (written <= 0) {
                const int error = written < 0 ? errno : EIO;
                throw std::system_error(error, std::generic_category(),
                                        "Cannot write event file: " + path_);
            }
            offset += static_cast<std::size_t>(written);
        }
    }

    std::string path_;
    int descriptor_ = -1;
};

std::optional<std::string> eventPath(int argc, char* argv[]) {
    if (argc == 1) return std::nullopt;
    if (argc == 3 && std::string{argv[1]} == "--events") {
        const std::string path = argv[2];
        if (!path.empty() && path.rfind("--", 0) != 0) return path;
    }
    throw std::invalid_argument("Usage: stream_demo [--events NEW_CSV], stream_demo --help, or stream_demo --describe");
}

int runDemo(const std::optional<std::string>& path) {
    const auto configs = sourceConfigs();
    std::array<SimulatedSensor, 2> sensors{
        SimulatedSensor{configs[0]}, SimulatedSensor{configs[1]}
    };
    const MonitorConfig monitorConfig;
    Monitor monitor(monitorConfig);
    for (const auto& sensor : sensors) {
        monitor.registerSensor({sensor.sensorId(), monitorConfig});
    }

    std::optional<EventCsvLog> log;
    if (path) {
        log.emplace(*path);
        log->writeHeader();
    }
    const auto emit = [&](const MonitorEvent& event) {
        printEvent(cout, event);
        if (log) log->append(event);
    };

    // One common origin: timestamps are elapsed milliseconds, not calendar time.
    const auto start = Clock::now();
    std::optional<long long> streamsFinishedAtMs;
    const long long observationDurationMs = monitorConfig.missingAfterMs;

    cout << "north and south registered; starting simulated streams..." << std::endl;

    while (!stopSignal) {
        const auto elapsedMs = std::chrono::duration_cast<milliseconds>(
            Clock::now() - start).count();

        // Check silence without inventing a measurement, even after a late wake.
        for (const auto& event : monitor.advanceTime(elapsedMs)) {
            emit(event);
        }

        // All adapters see this iteration's time; the monitor calls stay serialized.
        for (auto& sensor : sensors) {
            if (const auto reading = sensor.poll(elapsedMs)) {
                for (const auto& event : monitor.process(*reading)) {
                    emit(event);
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

    if (log) log->finish();
    if (stopSignal) {
        cout << "Stream demo stopped by request." << std::endl;
        return 128 + stopSignal;
    }
    cout << "Observation complete; stream demo stopped." << std::endl;
    return 0;
}
}

int main(int argc, char* argv[]) {
    try {
        if (argc == 2 && std::string{argv[1]} == "--help") {
            cout << "Usage: stream_demo [--events NEW_CSV]\n"
                 << "Run two simulated sensors and observe silence after their inputs end.\n"
                 << "--events creates a new CSV using the replay event schema.\n"
                 << "--describe prints the simulation profile as JSON without starting a run.\n"
                 << "The parent directory must exist; existing paths are refused.\n";
            return 0;
        }
        if (argc == 2 && std::string{argv[1]} == "--describe") {
            describe();
            return 0;
        }
        const auto path = eventPath(argc, argv);
        if (std::signal(SIGTERM, requestStop) == SIG_ERR || std::signal(SIGINT, requestStop) == SIG_ERR) {
            throw std::runtime_error("Cannot install stream shutdown handlers");
        }
        return runDemo(path);
    } catch (const std::exception& error) {
        std::cerr << "stream_demo: " << error.what() << '\n';
        return 1;
    }
}
