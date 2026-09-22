#include "simulated_sensor.h"
#include "monitor.h"

#include <stdexcept>
#include <utility>

SimulatedSensor::SimulatedSensor(SimulatedSensorConfig config)
    : config_(std::move(config)) {
    // Use the same identity rules as registration and replay.
    if (!validSensorId(config_.sensorId)) {
        throw std::invalid_argument("Invalid simulated sensor ID");
    }
    if (config_.firstReadingMs < 0 || config_.sampleIntervalMs <= 0) {
        throw std::invalid_argument("Simulated sensor timing requires firstReadingMs >= 0 and sampleIntervalMs > 0");
    }
}

const std::string& SimulatedSensor::sensorId() const {
    return config_.sensorId;
}

std::optional<SensorReading> SimulatedSensor::poll(long long elapsedMs) {
    if (elapsedMs < lastPollMs_) {
        throw std::invalid_argument("Sensor poll time must be nonnegative and never move backward");
    }
    lastPollMs_ = elapsedMs;

    if (finished() || elapsedMs < config_.firstReadingMs) return std::nullopt;

    // Schedule from actual delivery without catch-up bursts or deadline overflow.
    if (lastReadingMs_ && elapsedMs - *lastReadingMs_ < config_.sampleIntervalMs) {
        return std::nullopt;
    }

    SensorReading reading{config_.sensorId, elapsedMs, config_.distancesMeters[nextReading_]};
    ++nextReading_;
    lastReadingMs_ = elapsedMs;
    return reading;
}

bool SimulatedSensor::finished() const {
    return nextReading_ == config_.distancesMeters.size();
}
