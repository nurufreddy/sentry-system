#ifndef SENTRY_SIMULATED_SENSOR_H
#define SENTRY_SIMULATED_SENSOR_H

#include "sensor_reading.h"

#include <cstddef>
#include <optional>
#include <string>
#include <vector>

struct SimulatedSensorConfig {
    std::string sensorId = "north";
    // Raw measurements may include invalid values to exercise sensor faults.
    std::vector<double> distancesMeters{0.8, 0.7, 0.6, 2.0};
    long long firstReadingMs = 1200; // Offset from the shared session origin.
    long long sampleIntervalMs = 150;
};

// The caller owns the clock and serializes polling across all sensor adapters.
class SimulatedSensor {
public:
    // Owns a copy; validates identity/timing. An empty sequence is already finished.
    explicit SimulatedSensor(SimulatedSensorConfig config = {});
    const std::string& sensorId() const;

    // Nonblocking: one reading stamped with elapsedMs, or no reading available.
    // Negative/backward session milliseconds throw without changing state.
    // Equal poll timestamps are allowed; each delivery waits its configured interval.
    // Returned validity stays Unknown until the Monitor validates the distance.
    std::optional<SensorReading> poll(long long elapsedMs);
    bool finished() const;

private:
    SimulatedSensorConfig config_;
    std::size_t nextReading_ = 0;
    long long lastPollMs_ = 0;
    std::optional<long long> lastReadingMs_;
};

#endif
