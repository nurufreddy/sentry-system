#include "simulated_sensor.h"

#include <stdexcept>

std::optional<SensorReading> SimulatedSensor::poll(long long elapsedMs) {
    if (elapsedMs < lastPollMs_) {
        throw std::invalid_argument("Sensor poll time must be nonnegative and never move backward");
    }
    lastPollMs_ = elapsedMs;

    if (finished() || elapsedMs < firstReadingMs_) return std::nullopt;

    // Schedule from actual delivery without catch-up bursts or deadline overflow.
    if (lastReadingMs_ && elapsedMs - *lastReadingMs_ < sampleIntervalMs_) {
        return std::nullopt;
    }

    SensorReading reading{"north", elapsedMs, distances_[nextReading_]};
    ++nextReading_;
    lastReadingMs_ = elapsedMs;
    return reading;
}

bool SimulatedSensor::finished() const {
    return nextReading_ == distances_.size();
}
