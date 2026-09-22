#ifndef SENTRY_SIMULATED_SENSOR_H
#define SENTRY_SIMULATED_SENSOR_H

#include "sensor_reading.h"

#include <array>
#include <cstddef>
#include <optional>

// Fixed north scenario. The caller owns the clock and serializes polling.
class SimulatedSensor {
public:
    // Nonblocking: one reading stamped with elapsedMs, or no reading available.
    // Negative/backward session milliseconds throw without changing state.
    // Equal poll timestamps are allowed; readings remain at least 150 ms apart.
    // Returned validity stays Unknown until the Monitor validates the distance.
    std::optional<SensorReading> poll(long long elapsedMs);
    bool finished() const;

private:
    std::array<double, 4> distances_{0.8, 0.7, 0.6, 2.0};
    std::size_t nextReading_ = 0;
    long long lastPollMs_ = 0;
    std::optional<long long> lastReadingMs_;
    static constexpr long long firstReadingMs_ = 1200;
    static constexpr long long sampleIntervalMs_ = 150;
};

#endif
